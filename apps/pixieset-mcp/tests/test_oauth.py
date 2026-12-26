"""Tests for the self-contained OAuth 2.1 authorization server and Bearer middleware."""

from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from pixieset_mcp.config import Settings
from pixieset_mcp.oauth import OAuthServer, is_redirect_uri_allowed
from pixieset_mcp.server import create_server


def _settings(**overrides) -> Settings:
    base = {
        "mcp_host": "127.0.0.1",
        "mcp_port": 3000,
        "public_url": "https://pixieset-mcp.callmetak.com",
        "oauth_client_id": "gemini-client-123",
        "oauth_client_secret": "super-secret-value-0123456789abcdef",
        "token_signing_key": hashlib.sha256(b"signing-seed").digest(),
        "oauth_approval_password": None,
        "oauth_allowed_redirect_uris": (
            "https://vertexaisearch.cloud.google.com/oauth-redirect",
            "https://gemini.google.com/*",
            "http://localhost:*",
        ),
        "oauth_access_token_ttl": 3600,
        "oauth_refresh_token_ttl": 86400,
        "oauth_code_ttl": 300,
        "oauth_require_pkce": False,
        "allowed_hosts": ("pixieset-mcp.callmetak.com", "localhost", "127.0.0.1", "testserver"),
        "allowed_origins": ("https://pixieset-mcp.callmetak.com", "https://gemini.google.com"),
        "studio_base_url": "https://studio.pixieset.com/api/v1",
        "gallery_base_url": "https://galleries.pixieset.com/api/v1",
        "studio_cookie": "session_id=abc",
        "gallery_cookie": "session_id=abc",
        "studio_csrf_token": "",
        "gallery_csrf_token": "",
        "api_token": "",
        "pixieset_email": "",
        "pixieset_password": "",
        "allow_writes": True,
        "timeout_seconds": 10.0,
        "log_level": "WARNING",
        "session_file": None,
        "session_admin_password": None,
        "keepalive_seconds": 0,
        "browser_executable": "/usr/bin/chromium",
        "browser_session_ttl": 600,
    }
    base.update(overrides)
    return Settings(**base)


def _pkce_pair() -> tuple[str, str]:
    verifier = "a" * 64
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


def test_redirect_uri_allowlist():
    allowed = (
        "https://oauth-redirect.googleusercontent.com/*",
        "https://vertexaisearch.cloud.google.com/oauth-redirect",
        "https://gemini.google.com/*",
        "http://localhost:*",
    )
    assert is_redirect_uri_allowed("https://oauth-redirect.googleusercontent.com/r/abc123", allowed)
    assert is_redirect_uri_allowed("https://vertexaisearch.cloud.google.com/oauth-redirect", allowed)
    assert is_redirect_uri_allowed("https://gemini.google.com/oauth/cb", allowed)
    assert is_redirect_uri_allowed("http://localhost:8765/callback", allowed)
    assert not is_redirect_uri_allowed("https://evil.example/oauth-redirect", allowed)
    assert not is_redirect_uri_allowed("https://gemini.google.com.evil.example/cb", allowed)
    assert not is_redirect_uri_allowed("https://gemini.google.com/cb#frag", allowed)
    assert not is_redirect_uri_allowed("javascript:alert(1)", allowed)


async def test_discovery_metadata_and_401_challenge():
    app, _, pixieset_client, _ = create_server(_settings())
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="https://pixieset-mcp.callmetak.com"
        ) as http:
            unauth = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            assert unauth.status_code == 401
            assert (
                'resource_metadata="https://pixieset-mcp.callmetak.com/.well-known/oauth-protected-resource/mcp"'
                in unauth.headers["www-authenticate"]
            )

            prm = await http.get("/.well-known/oauth-protected-resource/mcp")
            assert prm.status_code == 200
            prm_body = prm.json()
            assert prm_body["resource"] == "https://pixieset-mcp.callmetak.com/mcp"
            assert prm_body["authorization_servers"] == ["https://pixieset-mcp.callmetak.com"]

            asm = await http.get("/.well-known/oauth-authorization-server")
            assert asm.status_code == 200
            asm_body = asm.json()
            assert asm_body["authorization_endpoint"] == "https://pixieset-mcp.callmetak.com/oauth/authorize"
            assert asm_body["token_endpoint"] == "https://pixieset-mcp.callmetak.com/oauth/token"
            assert "S256" in asm_body["code_challenge_methods_supported"]
            assert "authorization_code" in asm_body["grant_types_supported"]
            assert "client_credentials" in asm_body["grant_types_supported"]
    finally:
        await pixieset_client.aclose()


async def test_authorization_code_pkce_refresh_and_revoke_flow():
    settings = _settings(oauth_approval_password="approve-passphrase")
    app, _, pixieset_client, _ = create_server(settings)
    transport = httpx.ASGITransport(app=app)
    verifier, challenge = _pkce_pair()
    redirect_uri = "https://vertexaisearch.cloud.google.com/oauth-redirect"

    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="https://pixieset-mcp.callmetak.com",
            follow_redirects=False,
        ) as http:
            # 1. GET /oauth/authorize renders HTML consent form.
            res = await http.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": settings.oauth_client_id,
                    "redirect_uri": redirect_uri,
                    "state": "xyz-state",
                    "scope": "openid email profile",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
            )
            assert res.status_code == 200
            assert "Authorize Pixieset MCP" in res.text
            assert "form-action" not in res.headers.get("content-security-policy", "")
            assert res.text.index('value="approve"') < res.text.index('value="deny"')
            match = re.search(r'name="form_token" value="([^"]+)"', res.text)
            assert match is not None
            form_token = match.group(1)

            # 2. Wrong approval passphrase re-renders form without issuing a code.
            bad_pass = await http.post(
                "/oauth/authorize",
                data={
                    "form_token": form_token,
                    "decision": "approve",
                    "approval_password": "wrong",
                },
            )
            assert bad_pass.status_code == 200
            assert "Invalid approval passphrase" in bad_pass.text

            # 3. Correct approval passphrase redirects with single-use authorization code.
            approved = await http.post(
                "/oauth/authorize",
                data={
                    "form_token": form_token,
                    "decision": "approve",
                    "approval_password": "approve-passphrase",
                },
            )
            assert approved.status_code == 302
            location = urlparse(approved.headers["location"])
            assert location.scheme == "https"
            assert location.netloc == "vertexaisearch.cloud.google.com"
            qs = parse_qs(location.query)
            assert qs["state"] == ["xyz-state"]
            code = qs["code"][0]

            # 4. Wrong client secret is rejected at /oauth/token.
            bad_secret = await http.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": settings.oauth_client_id,
                    "client_secret": "wrong-secret",
                    "code_verifier": verifier,
                },
            )
            assert bad_secret.status_code == 401

            # 5. Valid exchange with HTTP Basic auth + PKCE verifier succeeds.
            basic = base64.b64encode(
                f"{settings.oauth_client_id}:{settings.oauth_client_secret}".encode("utf-8")
            ).decode("ascii")
            tok_res = await http.post(
                "/oauth/token",
                headers={"Authorization": f"Basic {basic}"},
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                },
            )
            assert tok_res.status_code == 200
            tokens = tok_res.json()
            assert tokens["token_type"] == "Bearer"
            assert tokens["access_token"]
            assert tokens["refresh_token"]
            assert tokens["scope"] == "pixieset:read pixieset:write"

            # 6. Reusing the same authorization code fails.
            replay = await http.post(
                "/oauth/token",
                headers={"Authorization": f"Basic {basic}"},
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                },
            )
            assert replay.status_code == 400

            # 7. Refresh token rotates cleanly.
            refreshed = await http.post(
                "/oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": tokens["refresh_token"],
                    "client_id": settings.oauth_client_id,
                    "client_secret": settings.oauth_client_secret,
                },
            )
            assert refreshed.status_code == 200
            new_access = refreshed.json()["access_token"]
            assert new_access != tokens["access_token"]

            # 8. Revoking access token causes subsequent /mcp requests to fail with 401.
            rev = await http.post(
                "/oauth/revoke",
                headers={"Authorization": f"Basic {basic}"},
                data={"token": new_access},
            )
            assert rev.status_code == 200

            denied = await http.post(
                "/mcp",
                headers={"Authorization": f"Bearer {new_access}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            assert denied.status_code == 401
    finally:
        await pixieset_client.aclose()


def test_stateless_tokens_survive_server_restart():
    settings = _settings()
    server_before = OAuthServer(settings)
    token = server_before._issue_token(token_use="access", scope="pixieset:read", ttl=3600)

    # Fresh OAuthServer instance simulates a container restart with the same env vars.
    server_after = OAuthServer(settings)
    claims = server_after.verify_token(token, expected_use="access")
    assert claims is not None
    assert claims["client_id"] == settings.oauth_client_id
    assert claims["scope"] == "pixieset:read"
