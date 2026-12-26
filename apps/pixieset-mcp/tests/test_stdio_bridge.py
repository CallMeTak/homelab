"""Tests for scripts/mcp_stdio_bridge.py."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

from pixieset_mcp.config import Settings
from pixieset_mcp.server import create_server


def _load_bridge():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "mcp_stdio_bridge.py"
    spec = importlib.util.spec_from_file_location("mcp_stdio_bridge", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["mcp_stdio_bridge"] = module
    spec.loader.exec_module(module)
    return module


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        mcp_host="127.0.0.1",
        mcp_port=3000,
        public_url="https://pixieset-mcp.example.com",
        oauth_client_id="bridge-client",
        oauth_client_secret="bridge-secret",
        token_signing_key=hashlib.sha256(b"bridge-signing-seed").digest(),
        oauth_approval_password="test-approval-password",
        oauth_allowed_redirect_uris=("https://oauth-redirect.googleusercontent.com/*",),
        oauth_access_token_ttl=3600,
        oauth_refresh_token_ttl=86400,
        oauth_code_ttl=300,
        oauth_require_pkce=False,
        allowed_hosts=("pixieset-mcp.example.com", "localhost", "127.0.0.1", "testserver"),
        allowed_origins=("https://pixieset-mcp.example.com",),
        studio_base_url="https://studio.pixieset.com/api/v1",
        gallery_base_url="https://galleries.pixieset.com/api/v1",
        studio_cookie="studio_manager_session=studio-cookie; XSRF-TOKEN=csrf-123",
        gallery_cookie="gallery_dashboard_session=gallery-cookie",
        studio_csrf_token="",
        gallery_csrf_token="",
        api_token="",
        pixieset_email="",
        pixieset_password="",
        allow_writes=True,
        allow_custom_requests=True,
        timeout_seconds=10.0,
        log_level="WARNING",
        session_file=str(tmp_path / "session.enc"),
        session_admin_password="admin-passphrase",
        keepalive_seconds=0,
    )


@pytest.mark.asyncio
async def test_stdio_bridge_authenticates_and_forwards_mcp(tmp_path: Path) -> None:
    bridge_mod = _load_bridge()

    def pixieset_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/watermarks":
            return httpx.Response(200, json={"data": [{"id": 7, "name": "Studio Mark"}]})
        return httpx.Response(404, json={"message": "not found"})

    app, _, _, _ = create_server(_settings(tmp_path), transport=httpx.MockTransport(pixieset_handler))

    async with app.app.router.lifespan_context(app.app):
        bridge = bridge_mod.PixiesetMcpBridge(
            base_url="https://pixieset-mcp.example.com/mcp",
            client_id="bridge-client",
            client_secret="bridge-secret",
            transport=httpx.ASGITransport(app=app),
        )
        try:
            init_out = await bridge.forward_line(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "test", "version": "1.0"},
                        },
                    }
                )
            )
            assert len(init_out) == 1
            init_payload = json.loads(init_out[0])
            assert init_payload["id"] == 1
            assert init_payload["result"]["serverInfo"]["name"] == "pixieset-mcp"

            notif_out = await bridge.forward_line(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
            )
            assert notif_out == []

            # Simulate an expired/invalid cached token; bridge must refresh once on 401.
            bridge._access_token = "invalid.token.value"
            bridge._token_expires_at = 9e12

            call_out = await bridge.forward_line(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "list_watermarks", "arguments": {}},
                    }
                )
            )
            assert len(call_out) == 1
            call_payload = json.loads(call_out[0])
            assert call_payload["id"] == 2
            assert call_payload["result"]["isError"] is False
            assert "Studio Mark" in call_payload["result"]["content"][0]["text"]
        finally:
            await bridge.aclose()
