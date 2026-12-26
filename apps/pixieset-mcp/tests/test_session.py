"""Tests for encrypted session store, keep-alive cookie rotation, /session UI, and /session/sync."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from pixieset_mcp.client import PixiesetClient, PixiesetError
from pixieset_mcp.config import Settings
from pixieset_mcp.server import create_server
from pixieset_mcp.session_store import EncryptedSessionStore


def _settings(tmp_path: Path | None = None, **overrides) -> Settings:
    base = {
        "mcp_host": "127.0.0.1",
        "mcp_port": 3000,
        "public_url": "https://pixieset-mcp.callmetak.com",
        "oauth_client_id": "gemini-client",
        "oauth_client_secret": "gemini-secret-0123456789abcdef",
        "token_signing_key": hashlib.sha256(b"session-test-seed").digest(),
        "oauth_approval_password": "admin-passphrase",
        "oauth_allowed_redirect_uris": ("https://oauth-redirect.googleusercontent.com/*",),
        "oauth_access_token_ttl": 3600,
        "oauth_refresh_token_ttl": 86400,
        "oauth_code_ttl": 300,
        "oauth_require_pkce": False,
        "allowed_hosts": ("pixieset-mcp.callmetak.com", "localhost", "127.0.0.1", "testserver"),
        "allowed_origins": ("https://pixieset-mcp.callmetak.com", "https://gemini.google.com"),
        "studio_base_url": "https://studio.pixieset.com/api/v1",
        "gallery_base_url": "https://galleries.pixieset.com/api/v1",
        "studio_cookie": "",
        "gallery_cookie": "",
        "studio_csrf_token": "",
        "gallery_csrf_token": "",
        "api_token": "",
        "pixieset_email": "",
        "pixieset_password": "",
        "allow_writes": True,
        "allow_custom_requests": True,
        "timeout_seconds": 10.0,
        "log_level": "WARNING",
        "session_file": str(tmp_path / "session.enc") if tmp_path else None,
        "session_admin_password": "admin-passphrase",
        "keepalive_seconds": 0,
    }
    base.update(overrides)
    return Settings(**base)


def test_encrypted_session_store_roundtrip_and_key_isolation(tmp_path: Path):
    path = tmp_path / "session.enc"
    key1 = hashlib.sha256(b"key-one").digest()
    key2 = hashlib.sha256(b"key-two").digest()

    store = EncryptedSessionStore(str(path), key1)
    assert store.load() is None

    store.save(
        studio_cookie="studio_manager_session=secret-studio; XSRF-TOKEN=abc",
        gallery_cookie="gallery_session=secret-gallery",
        studio_csrf_token="studio-meta-csrf",
        gallery_csrf_token="gallery-meta-csrf",
    )
    raw = path.read_bytes()
    assert b"secret-studio" not in raw
    assert b"secret-gallery" not in raw
    assert b"gallery-meta-csrf" not in raw

    loaded = store.load()
    assert loaded is not None
    assert loaded.studio_cookie == "studio_manager_session=secret-studio; XSRF-TOKEN=abc"
    assert loaded.gallery_cookie == "gallery_session=secret-gallery"
    assert loaded.studio_csrf_token == "studio-meta-csrf"
    assert loaded.gallery_csrf_token == "gallery-meta-csrf"

    wrong_key_store = EncryptedSessionStore(str(path), key2)
    assert wrong_key_store.load() is None


async def test_keepalive_persists_rotated_cookies_across_restart(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "studio.pixieset.com":
            return httpx.Response(
                200,
                json={"data": {"unread": 0}},
                headers={"Set-Cookie": "studio_manager_session=rotated-studio-2; Path=/; HttpOnly"},
            )
        if request.url.host == "galleries.pixieset.com":
            return httpx.Response(
                200,
                json={"data": {"ok": True}},
                headers={"Set-Cookie": "gallery_session=rotated-gallery-2; Path=/; HttpOnly"},
            )
        return httpx.Response(404)

    settings = _settings(
        tmp_path,
        studio_cookie="studio_manager_session=initial-studio",
        gallery_cookie="gallery_session=initial-gallery",
    )
    client1 = PixiesetClient(settings, transport=httpx.MockTransport(handler))
    try:
        res = await client1.keepalive_tick()
        assert res == {"studio": True, "gallery": True}
    finally:
        await client1.aclose()

    restarted_settings = _settings(tmp_path, studio_cookie="", gallery_cookie="")
    seen_cookies: dict[str, str] = {}

    def verify_handler(request: httpx.Request) -> httpx.Response:
        seen_cookies[request.url.host] = request.headers.get("cookie", "")
        return httpx.Response(200, json={"data": {}})

    client2 = PixiesetClient(restarted_settings, transport=httpx.MockTransport(verify_handler))
    try:
        await client2.request("studio", "GET", "/notifications/all")
        await client2.request("gallery", "GET", "/data/bootstrap")
        assert "rotated-studio-2" in seen_cookies["studio.pixieset.com"]
        assert "rotated-gallery-2" in seen_cookies["galleries.pixieset.com"]
    finally:
        await client2.aclose()


async def test_401_error_points_to_session_login_url():
    client = PixiesetClient(
        _settings(studio_cookie="studio_manager_session=expired"),
        transport=httpx.MockTransport(lambda req: httpx.Response(401, json={"error": "Unauthorized"})),
    )
    try:
        with pytest.raises(PixiesetError) as exc_info:
            await client.request("studio", "GET", "/clients/")
        assert "https://pixieset-mcp.callmetak.com/session" in exc_info.value.message
    finally:
        await client.aclose()


def test_session_ui_disabled_without_admin_password():
    app, _, _, _ = create_server(_settings(session_admin_password=None, oauth_approval_password=None))
    with TestClient(app, base_url="https://pixieset-mcp.callmetak.com") as client:
        assert client.get("/session").status_code == 503
        assert client.post("/session/sync", json={"studio_cookie": "a=b"}).status_code == 503


def test_session_extension_sync_and_dashboard_flow(tmp_path: Path):
    def mock_pixieset(request: httpx.Request) -> httpx.Response:
        cookie = request.headers.get("cookie", "")
        if request.url.host == "studio.pixieset.com" and "studio_ok=1" in cookie:
            return httpx.Response(200, json={"data": {"unread": 0}})
        if request.url.host == "galleries.pixieset.com" and "gallery_ok=1" in cookie:
            return httpx.Response(200, json={"data": {"account": "tak"}})
        return httpx.Response(401, json={"error": "Unauthorized"})

    app, _, _, _ = create_server(_settings(tmp_path), transport=httpx.MockTransport(mock_pixieset))
    with TestClient(app, base_url="https://pixieset-mcp.callmetak.com") as client:
        # Unauthenticated sync fails with 401.
        assert client.post("/session/sync", json={"studio_cookie": "studio_ok=1"}).status_code == 401
        assert (
            client.post(
                "/session/sync",
                headers={"X-Session-Passphrase": "wrong"},
                json={"studio_cookie": "studio_ok=1"},
            ).status_code
            == 401
        )

        # Authenticated 1-click extension sync saves both surfaces + per-surface CSRF tokens and verifies.
        sync = client.post(
            "/session/sync",
            headers={"X-Session-Passphrase": "admin-passphrase"},
            json={
                "studio_cookie": "studio_ok=1; XSRF-TOKEN=studio-xsrf",
                "gallery_cookie": "gallery_ok=1",
                "studio_csrf_token": "",
                "gallery_csrf_token": "gallery-meta-token",
            },
        )
        assert sync.status_code == 200
        body = sync.json()
        assert body["ok"] is True
        assert body["studio_authenticated"] is True
        assert body["gallery_authenticated"] is True
        assert body["session"]["persistent_store_enabled"] is True

        # Verify endpoint works with passphrase header.
        verify = client.post(
            "/session/verify",
            headers={"X-Session-Passphrase": "admin-passphrase"},
        )
        assert verify.status_code == 200
        assert verify.json()["studio_authenticated"] is True
        assert verify.json()["gallery_authenticated"] is True

        # Dashboard login sets HttpOnly cookie and renders status.
        assert client.get("/session/status").status_code == 401
        login = client.post(
            "/session/login",
            data={"passphrase": "admin-passphrase"},
            follow_redirects=False,
        )
        assert login.status_code == 303
        dash = client.get("/session")
        assert dash.status_code == 200
        assert "1-Click Browser Extension" in dash.text
        assert client.get("/session/status").status_code == 200

        # Logout clears cookie.
        out = client.post("/session/logout", follow_redirects=False)
        assert out.status_code == 303
        assert client.get("/session/status").status_code == 401
