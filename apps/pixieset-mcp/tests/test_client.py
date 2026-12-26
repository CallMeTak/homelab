"""Tests for PixiesetClient, ID validation, CSRF handling, and tool registration."""

from __future__ import annotations

import httpx
import pytest

from pixieset_mcp.client import (
    PixiesetClient,
    PixiesetError,
    validate_currency,
    validate_date,
    validate_numeric_id,
    validate_prefixed_id,
    validate_timezone,
)
from pixieset_mcp.config import Settings
from pixieset_mcp.server import create_server


def _settings(**overrides) -> Settings:
    base = {
        "mcp_host": "127.0.0.1",
        "mcp_port": 3000,
        "public_url": "https://pixieset-mcp.callmetak.com",
        "oauth_client_id": "test-client",
        "oauth_client_secret": "test-secret-0123456789abcdef",
        "token_signing_key": b"0" * 32,
        "oauth_approval_password": None,
        "oauth_allowed_redirect_uris": ("https://vertexaisearch.cloud.google.com/oauth-redirect",),
        "oauth_access_token_ttl": 3600,
        "oauth_refresh_token_ttl": 86400,
        "oauth_code_ttl": 300,
        "oauth_require_pkce": False,
        "allowed_hosts": ("pixieset-mcp.callmetak.com", "localhost", "127.0.0.1", "testserver"),
        "allowed_origins": ("https://pixieset-mcp.callmetak.com", "https://gemini.google.com"),
        "studio_base_url": "https://studio.pixieset.com/api/v1",
        "gallery_base_url": "https://galleries.pixieset.com/api/v1",
        "studio_cookie": "session_id=studio123; XSRF-TOKEN=csrf%2Btoken%3D1",
        "gallery_cookie": "session_id=gallery456; XSRF-TOKEN=studio-shared; GD-XSRF-TOKEN=gallery%2Bxsrf%3D2",
        "studio_csrf_token": "",
        "gallery_csrf_token": "",
        "api_token": "",
        "pixieset_email": "",
        "pixieset_password": "",
        "allow_writes": True,
        "allow_custom_requests": True,
        "timeout_seconds": 10.0,
        "log_level": "WARNING",
        "session_file": None,
        "session_admin_password": None,
        "keepalive_seconds": 0,
    }
    base.update(overrides)
    return Settings(**base)


def test_id_and_parameter_validators():
    assert validate_prefixed_id("cl_ABC123DEF456GHI789JKL012MNO345", "cl_", "client_id") == (
        "cl_ABC123DEF456GHI789JKL012MNO345"
    )
    assert validate_numeric_id("90516387", "collection_id") == "90516387"
    assert validate_currency("USD") == "usd"
    assert validate_date("2026-12-21") == "2026-12-21"
    assert validate_timezone("America/New_York") == "America/New_York"

    with pytest.raises(PixiesetError):
        validate_prefixed_id("in_wrong_prefix", "cl_", "client_id")
    with pytest.raises(PixiesetError):
        validate_prefixed_id("cl_../../etc/passwd", "cl_", "client_id")
    with pytest.raises(PixiesetError):
        validate_numeric_id("90516387/../../x", "collection_id")
    with pytest.raises(PixiesetError):
        validate_currency("usdt")
    with pytest.raises(PixiesetError):
        validate_timezone("../../etc")


async def test_client_sends_cookies_and_auto_xsrf_on_writes():
    import base64
    import json

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.host == "studio.pixieset.com":
            return httpx.Response(200, json={"data": {"id": "cl_1234567890"}})
        return httpx.Response(200, json={"data": {"id": 90516387}})

    client = PixiesetClient(_settings(), transport=httpx.MockTransport(handler))
    try:
        res_get = await client.request("studio", "GET", "/clients/", params={"page": 1, "types": None})
        assert res_get == {"data": {"id": "cl_1234567890"}}
        assert captured[0].headers["cookie"] == "session_id=studio123; XSRF-TOKEN=csrf%2Btoken%3D1"
        assert "x-csrf-token" not in captured[0].headers
        assert "x-xsrf-token" not in captured[0].headers
        assert "types" not in str(captured[0].url)

        # Auto-extracted XSRF-TOKEN cookie must send ONLY X-XSRF-TOKEN (never X-CSRF-Token).
        await client.request("studio", "POST", "/clients/", json_body={"first_name": "Ada"})
        assert captured[1].headers["x-xsrf-token"] == "csrf+token=1"
        assert "x-csrf-token" not in captured[1].headers
        assert captured[1].headers["origin"] == "https://studio.pixieset.com"
        assert captured[1].headers["referer"] == "https://studio.pixieset.com/"

        await client.request("gallery", "GET", "/collections/90516387")
        assert captured[2].url.host == "galleries.pixieset.com"
        assert (
            captured[2].headers["cookie"]
            == "session_id=gallery456; XSRF-TOKEN=studio-shared; GD-XSRF-TOKEN=gallery%2Bxsrf%3D2"
        )

        # Gallery writes prefer GD-XSRF-TOKEN over Studio's .pixieset.com XSRF-TOKEN.
        await client.request("gallery", "PUT", "/collections/90516387", json_body={"name": "Wed"})
        assert captured[3].headers["x-xsrf-token"] == "gallery+xsrf=2"
        assert "x-csrf-token" not in captured[3].headers
        assert captured[3].headers["origin"] == "https://galleries.pixieset.com"
    finally:
        await client.aclose()

    # Plaintext PIXIESET_STUDIO_CSRF_TOKEN sends ONLY to Studio; Gallery uses its own token.
    plain_captured: list[httpx.Request] = []
    plain_client = PixiesetClient(
        _settings(
            studio_csrf_token="studio_plain_csrf_token_1234567890",
            gallery_csrf_token="gallery_plain_csrf_token_0987654321",
        ),
        transport=httpx.MockTransport(
            lambda req: (plain_captured.append(req), httpx.Response(200, json={"ok": True}))[1]
        ),
    )
    try:
        await plain_client.request("studio", "POST", "/clients/", json_body={"first_name": "Ada"})
        await plain_client.request("gallery", "PUT", "/collections/90516387", json_body={"name": "Wed"})
        assert plain_captured[0].headers["x-csrf-token"] == "studio_plain_csrf_token_1234567890"
        assert "x-xsrf-token" not in plain_captured[0].headers
        assert plain_captured[1].headers["x-csrf-token"] == "gallery_plain_csrf_token_0987654321"
        assert "x-xsrf-token" not in plain_captured[1].headers
    finally:
        await plain_client.aclose()

    # Encrypted Laravel XSRF-TOKEN pasted into studio_csrf_token still sends ONLY X-XSRF-TOKEN.
    enc_payload = base64.b64encode(
        json.dumps({"iv": "abc", "value": "def", "mac": "ghi"}).encode("utf-8")
    ).decode("ascii")
    enc_captured: list[httpx.Request] = []
    enc_client = PixiesetClient(
        _settings(studio_csrf_token=enc_payload),
        transport=httpx.MockTransport(
            lambda req: (enc_captured.append(req), httpx.Response(200, json={"ok": True}))[1]
        ),
    )
    try:
        await enc_client.request("studio", "POST", "/clients/", json_body={"first_name": "Ada"})
        assert enc_captured[0].headers["x-xsrf-token"] == enc_payload
        assert "x-csrf-token" not in enc_captured[0].headers
    finally:
        await enc_client.aclose()


async def test_client_reauthenticates_once_on_401_when_login_configured():
    calls = {"clients": 0, "login_post": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login" and request.method == "GET":
            return httpx.Response(200, text="login", headers={"Set-Cookie": "XSRF-TOKEN=freshcsrf"})
        if request.url.path == "/login" and request.method == "POST":
            calls["login_post"] += 1
            return httpx.Response(200, text="ok", headers={"Set-Cookie": "pixieset_session=new_sess"})
        if request.url.path == "/api/v1/clients/":
            calls["clients"] += 1
            if "new_sess" not in request.headers.get("cookie", ""):
                return httpx.Response(401, json={"error": "Unauthorized"})
            return httpx.Response(200, json={"data": [{"id": "cl_ABC1234567"}]})
        return httpx.Response(404)

    settings = _settings(
        studio_cookie="pixieset_session=expired",
        pixieset_email="photo@example.com",
        pixieset_password="secret-password",
    )
    client = PixiesetClient(settings, transport=httpx.MockTransport(handler))
    try:
        data = await client.request("studio", "GET", "/clients/")
        assert data == {"data": [{"id": "cl_ABC1234567"}]}
        assert calls["login_post"] == 1
        assert calls["clients"] == 2
    finally:
        await client.aclose()


async def test_client_retries_transient_503_on_get_only():
    attempts = {"get": 0, "post": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            attempts["get"] += 1
            if attempts["get"] == 1:
                return httpx.Response(503, json={"error": "Unavailable"})
            return httpx.Response(200, json={"data": []})
        attempts["post"] += 1
        return httpx.Response(503, json={"error": "Unavailable"})

    client = PixiesetClient(_settings(), transport=httpx.MockTransport(handler))
    try:
        res = await client.request("studio", "GET", "/clients/")
        assert res == {"data": []}
        assert attempts["get"] == 2

        with pytest.raises(PixiesetError) as exc_info:
            await client.request("studio", "POST", "/clients/", json_body={"first_name": "Ada"})
        assert exc_info.value.status_code == 503
        assert attempts["post"] == 1
    finally:
        await client.aclose()


async def test_write_tools_not_registered_when_writes_disabled():
    _, mcp_ro, client_ro, _ = create_server(_settings(allow_writes=False))
    _, mcp_rw, client_rw, _ = create_server(_settings(allow_writes=True))
    try:
        ro_names = {tool.name for tool in await mcp_ro.list_tools()}
        rw_names = {tool.name for tool in await mcp_rw.list_tools()}
        assert "list_clients" in ro_names
        assert "get_collection_downloads" in ro_names
        assert "create_client" not in ro_names
        assert "delete_coupon" not in ro_names
        assert "update_collection" not in ro_names

        assert "create_client" in rw_names
        assert "delete_coupon" in rw_names
        assert "update_collection" in rw_names
    finally:
        await client_ro.aclose()
        await client_rw.aclose()
