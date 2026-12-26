"""Tests for encrypted session store, keep-alive cookie rotation, and /session auth."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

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
        "timeout_seconds": 10.0,
        "log_level": "WARNING",
        "session_file": str(tmp_path / "session.enc") if tmp_path else None,
        "session_admin_password": "admin-passphrase",
        "keepalive_seconds": 0,
        "browser_executable": "/usr/bin/chromium",
        "browser_session_ttl": 600,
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
    )
    raw = path.read_bytes()
    assert b"secret-studio" not in raw
    assert b"secret-gallery" not in raw

    loaded = store.load()
    assert loaded is not None
    assert loaded.studio_cookie == "studio_manager_session=secret-studio; XSRF-TOKEN=abc"
    assert loaded.gallery_cookie == "gallery_session=secret-gallery"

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

    # Simulate container restart with empty env cookies: persisted rotated cookies must load.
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
        res = client.get("/session")
        assert res.status_code == 503


def test_session_ui_auth_cookie_and_websocket_gate(tmp_path: Path):
    app, _, _, _ = create_server(_settings(tmp_path))
    with TestClient(app, base_url="https://pixieset-mcp.callmetak.com") as client:
        # Unauthenticated /session renders login page; /session/status returns 401.
        login_page = client.get("/session")
        assert login_page.status_code == 200
        assert "Admin passphrase" in login_page.text
        assert client.get("/session/status").status_code == 401

        # Unauthenticated WebSocket is rejected.
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/session/ws"):
                pass

        # Wrong passphrase stays on login page.
        bad = client.post("/session/login", data={"passphrase": "wrong"}, follow_redirects=False)
        assert bad.status_code == 200
        assert "Invalid admin passphrase" in bad.text

        # Correct passphrase sets HttpOnly cookie and unlocks /session/status and /session/ws.
        ok = client.post(
            "/session/login",
            data={"passphrase": "admin-passphrase"},
            follow_redirects=False,
        )
        assert ok.status_code == 303
        assert ok.headers["location"] == "/session"

        dash = client.get("/session")
        assert dash.status_code == 200
        assert "Start Pixieset Sign-In" in dash.text

        status = client.get("/session/status")
        assert status.status_code == 200
        body = status.json()
        assert body["browser_running"] is False
        assert body["persistent_store_enabled"] is True

        # Wrong Origin on WebSocket is rejected even with valid admin cookie.
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "wss://pixieset-mcp.callmetak.com/session/ws",
                headers={"Origin": "https://evil.example"},
            ):
                pass

        # Same-origin authenticated WebSocket connects cleanly.
        with client.websocket_connect(
            "wss://pixieset-mcp.callmetak.com/session/ws",
            headers={"Origin": "https://pixieset-mcp.callmetak.com"},
        ) as ws:
            ws.send_json({"type": "key", "key": "Enter"})

        # Logout clears cookie.
        out = client.post("/session/logout", follow_redirects=False)
        assert out.status_code == 303
        assert client.get("/session/status").status_code == 401
