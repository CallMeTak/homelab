"""End-to-end Streamable HTTP MCP tests with OAuth 2.1 authentication."""

from __future__ import annotations

import hashlib
import json

import httpx
from starlette.testclient import TestClient

from pixieset_mcp.config import Settings
from pixieset_mcp.server import create_server


def _settings() -> Settings:
    return Settings(
        mcp_host="127.0.0.1",
        mcp_port=3000,
        public_url="https://pixieset-mcp.callmetak.com",
        oauth_client_id="gemini-client",
        oauth_client_secret="gemini-secret-0123456789abcdef",
        token_signing_key=hashlib.sha256(b"e2e-signing-seed").digest(),
        oauth_approval_password=None,
        oauth_allowed_redirect_uris=("https://vertexaisearch.cloud.google.com/oauth-redirect",),
        oauth_access_token_ttl=3600,
        oauth_refresh_token_ttl=86400,
        oauth_code_ttl=300,
        oauth_require_pkce=False,
        allowed_hosts=("pixieset-mcp.callmetak.com", "localhost", "127.0.0.1", "testserver"),
        allowed_origins=("https://pixieset-mcp.callmetak.com", "https://gemini.google.com"),
        studio_base_url="https://studio.pixieset.com/api/v1",
        gallery_base_url="https://galleries.pixieset.com/api/v1",
        studio_cookie="session_id=studio-cookie; XSRF-TOKEN=csrf-123",
        gallery_cookie="session_id=gallery-cookie",
        studio_csrf_token="",
        gallery_csrf_token="",
        api_token="",
        pixieset_email="",
        pixieset_password="",
        allow_writes=True,
        timeout_seconds=10.0,
        log_level="WARNING",
        session_file=None,
        session_admin_password="admin-passphrase",
        keepalive_seconds=0,
        browser_executable="/usr/bin/chromium",
        browser_session_ttl=600,
    )


def _mock_pixieset_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "studio.pixieset.com":
            if request.url.path == "/api/v1/notifications/all":
                return httpx.Response(200, json={"data": {"unread": 1}})
            if request.url.path == "/api/v1/clients/" and request.method == "GET":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "cl_ABC123DEF456GHI789JKL012MNO345",
                                "first_name": "Jane",
                                "last_name": "Doe",
                                "email": "jane@example.com",
                            }
                        ],
                        "meta": {"current_page": 1, "total": 1},
                    },
                )
            if request.url.path == "/api/v1/coupons" and request.method == "POST":
                body = json.loads(request.content.decode("utf-8"))
                return httpx.Response(
                    201,
                    json={
                        "data": {
                            "id": "cou_COU001ABC123DEF456GHI789JKL01",
                            "code": body["code"],
                            "discount_type": body["discount_type"],
                            "discount_value": body["discount_value"],
                        }
                    },
                )
        if request.url.host == "galleries.pixieset.com":
            if request.url.path == "/api/v1/data/bootstrap":
                return httpx.Response(200, json={"data": {"account": "tak-studio"}})
            if request.url.path == "/api/v1/collections/90516387/downloads/":
                return httpx.Response(200, json={"data": {"total_downloads": 42}})
        return httpx.Response(404, json={"error": "Not found"})

    return httpx.MockTransport(handler)


def test_mcp_streamable_http_end_to_end():
    settings = _settings()
    app, _, _, _ = create_server(settings, transport=_mock_pixieset_transport())

    with TestClient(app, base_url="https://pixieset-mcp.callmetak.com") as client:
        # Health check works unauthenticated.
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        # Obtain Bearer access token via client_credentials grant.
        token_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": settings.oauth_client_id,
                "client_secret": settings.oauth_client_secret,
            },
        )
        assert token_resp.status_code == 200
        access_token = token_resp.json()["access_token"]

        mcp_headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Host": "pixieset-mcp.callmetak.com",
        }

        # Invalid Host header is rejected by DNS rebinding protection.
        bad_host = client.post(
            "/mcp",
            headers={**mcp_headers, "Host": "evil.attacker.example"},
            json={"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
        )
        assert bad_host.status_code == 421

        # Initialize MCP session.
        init = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "gemini-test", "version": "1.0"},
                },
            },
        )
        assert init.status_code == 200
        init_json = init.json()
        assert init_json["result"]["serverInfo"]["name"] == "pixieset-mcp"

        # List tools.
        listed = client.post(
            "/mcp",
            headers=mcp_headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert listed.status_code == 200
        tool_names = {t["name"] for t in listed.json()["result"]["tools"]}
        assert "verify_pixieset_auth" in tool_names
        assert "list_clients" in tool_names
        assert "get_collection_downloads" in tool_names
        assert "create_coupon" in tool_names

        # Call Studio read tool.
        call_clients = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "list_clients", "arguments": {"page": 1}},
            },
        )
        assert call_clients.status_code == 200
        clients_payload = json.loads(call_clients.json()["result"]["content"][0]["text"])
        assert clients_payload["data"][0]["email"] == "jane@example.com"

        # Call Gallery read tool.
        call_dl = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "get_collection_downloads",
                    "arguments": {"collection_id": "90516387", "download_type": "all"},
                },
            },
        )
        assert call_dl.status_code == 200
        dl_payload = json.loads(call_dl.json()["result"]["content"][0]["text"])
        assert dl_payload["data"]["total_downloads"] == 42

        # Call Studio write tool.
        call_coupon = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "create_coupon",
                    "arguments": {
                        "code": "SPRING20",
                        "discount_type": "percentage",
                        "discount_value": 20,
                    },
                },
            },
        )
        assert call_coupon.status_code == 200
        coupon_payload = json.loads(call_coupon.json()["result"]["content"][0]["text"])
        assert coupon_payload["data"]["code"] == "SPRING20"

        # Call auth verification tool.
        call_verify = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "verify_pixieset_auth", "arguments": {}},
            },
        )
        assert call_verify.status_code == 200
        verify_payload = json.loads(call_verify.json()["result"]["content"][0]["text"])
        assert verify_payload["studio_authenticated"] is True
        assert verify_payload["gallery_authenticated"] is True
        assert verify_payload["writes_enabled"] is True
