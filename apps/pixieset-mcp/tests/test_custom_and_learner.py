"""Tests for pixieset_custom_request and scripts/learn_api.py spec extraction."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import httpx
from starlette.testclient import TestClient

from pixieset_mcp.client import validate_custom_path
from pixieset_mcp.config import Settings
from pixieset_mcp.server import create_server


def _load_learn_api():
    import sys

    script_path = Path(__file__).resolve().parent.parent / "scripts" / "learn_api.py"
    spec = importlib.util.spec_from_file_location("learn_api", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["learn_api"] = module
    spec.loader.exec_module(module)
    return module


def _settings(**overrides) -> Settings:
    base = {
        "mcp_host": "127.0.0.1",
        "mcp_port": 3000,
        "public_url": "https://pixieset-mcp.callmetak.com",
        "oauth_client_id": "gemini-client",
        "oauth_client_secret": "gemini-secret-0123456789abcdef",
        "token_signing_key": hashlib.sha256(b"custom-req-seed").digest(),
        "oauth_approval_password": None,
        "oauth_allowed_redirect_uris": ("https://oauth-redirect.googleusercontent.com/*",),
        "oauth_access_token_ttl": 3600,
        "oauth_refresh_token_ttl": 86400,
        "oauth_code_ttl": 300,
        "oauth_require_pkce": False,
        "allowed_hosts": ("pixieset-mcp.callmetak.com", "localhost", "127.0.0.1", "testserver"),
        "allowed_origins": ("https://pixieset-mcp.callmetak.com",),
        "studio_base_url": "https://studio.pixieset.com/api/v1",
        "gallery_base_url": "https://galleries.pixieset.com/api/v1",
        "studio_cookie": "studio_manager_session=s1; XSRF-TOKEN=studio-xsrf",
        "gallery_cookie": "gallery_dashboard_session=g1; GD-XSRF-TOKEN=gallery-xsrf",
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


def test_validate_custom_path_blocks_traversal_and_hosts():
    assert validate_custom_path("/collections/90516387/galleries") == "/collections/90516387/galleries"
    assert validate_custom_path("/api/v2/sets/123") == "/api/v2/sets/123"
    for bad in ("", "collections", "//evil.example/x", "/a/../b", "/x?foo=bar", "https://evil.example"):
        try:
            validate_custom_path(bad)
            raise AssertionError(f"expected failure for {bad!r}")
        except Exception:
            pass


def test_pixieset_custom_request_e2e_and_write_gating():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {"url": str(request.url), "method": request.method}})

    # 1. With writes enabled: POST to /collections/90516387/galleries and /api/v2/... work.
    settings = _settings(allow_writes=True)
    app, _, _, _ = create_server(settings, transport=httpx.MockTransport(handler))
    with TestClient(app, base_url="https://pixieset-mcp.callmetak.com") as client:
        tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": settings.oauth_client_id,
                "client_secret": settings.oauth_client_secret,
            },
        ).json()["access_token"]
        headers = {
            "Authorization": f"Bearer {tok}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Host": "pixieset-mcp.callmetak.com",
        }

        res1 = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "pixieset_custom_request",
                    "arguments": {
                        "surface": "gallery",
                        "method": "POST",
                        "path": "/collections/90516387/galleries",
                        "json_body": {"name": "Ceremony"},
                    },
                },
            },
        )
        assert res1.status_code == 200
        payload1 = json.loads(res1.json()["result"]["content"][0]["text"])
        assert payload1["data"]["url"] == "https://galleries.pixieset.com/api/v1/collections/90516387/galleries"
        assert seen[0].headers["x-xsrf-token"] == "gallery-xsrf"

        # Path starting with /api/ resolves against the surface origin (for v2 endpoints).
        res2 = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "pixieset_custom_request",
                    "arguments": {
                        "surface": "gallery",
                        "method": "GET",
                        "path": "/api/v2/collections/90516387/sets",
                        "params": {"limit": 10},
                    },
                },
            },
        )
        assert res2.status_code == 200
        payload2 = json.loads(res2.json()["result"]["content"][0]["text"])
        assert payload2["data"]["url"] == "https://galleries.pixieset.com/api/v2/collections/90516387/sets?limit=10"

    # 2. With writes disabled: non-GET custom requests are rejected.
    ro_settings = _settings(allow_writes=False)
    ro_app, _, _, _ = create_server(ro_settings, transport=httpx.MockTransport(handler))
    with TestClient(ro_app, base_url="https://pixieset-mcp.callmetak.com") as client:
        tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": ro_settings.oauth_client_id,
                "client_secret": ro_settings.oauth_client_secret,
            },
        ).json()["access_token"]
        headers = {
            "Authorization": f"Bearer {tok}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Host": "pixieset-mcp.callmetak.com",
        }
        denied = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "pixieset_custom_request",
                    "arguments": {
                        "surface": "gallery",
                        "method": "DELETE",
                        "path": "/collections/90516387/galleries/129003127",
                    },
                },
            },
        )
        assert denied.status_code == 200
        denied_payload = json.loads(denied.json()["result"]["content"][0]["text"])
        assert denied_payload["error"] == "writes_disabled"


def test_learn_api_normalizes_and_diffs_extension_and_har_captures(tmp_path: Path):
    learn_api = _load_learn_api()

    capture = {
        "format": "pixieset-mcp-capture-v1",
        "calls": [
            {
                "surface": "gallery",
                "method": "GET",
                "path": "/api/v1/collections/90516387/galleries",
                "status": 200,
                "response_body": {"data": [{"id": 129003127, "name": "Highlights"}]},
            },
            {
                "surface": "gallery",
                "method": "POST",
                "path": "/api/v1/collections/90516387/galleries",
                "request_body": {"name": "Reception", "password": "secret"},
                "status": 201,
                "response_body": {"data": {"id": 129003999, "name": "Reception"}},
            },
            {
                "surface": "gallery",
                "method": "PUT",
                "path": "/api/v1/collections/90516387/galleries/129003999",
                "request_body": {"name": "Dancing"},
                "status": 200,
                "response_body": {"data": {"id": 129003999, "name": "Dancing"}},
            },
        ],
    }
    cap_path = tmp_path / "capture.json"
    cap_path.write_text(json.dumps(capture), encoding="utf-8")

    calls = learn_api.load_calls_from_file(cap_path)
    records = learn_api.aggregate_endpoints(calls)
    by_sig = {(r.surface, r.method, r.path_template): r for r in records}

    # Existing endpoint is marked implemented=True
    existing = by_sig[("gallery", "GET", "/collections/{collection_id}/galleries")]
    assert existing.implemented is True

    # Newly discovered set create & rename endpoints are marked implemented=False
    created = by_sig[("gallery", "POST", "/collections/{collection_id}/galleries")]
    assert created.implemented is False
    assert created.sample_request["password"] == "<redacted>"
    assert created.request_schema == {"name": "string", "password": "string"}

    renamed = by_sig[("gallery", "PUT", "/collections/{collection_id}/galleries/{gallery_id}")]
    assert renamed.implemented is False

    md = learn_api.render_markdown(records)
    assert "New / Unimplemented Endpoints" in md
    assert "pixieset_custom_request" in md
