"""Self-contained OAuth 2.1 authorization server and resource metadata for pixieset-mcp.

Implements:
- RFC 9728 Protected Resource Metadata (/.well-known/oauth-protected-resource[/mcp])
- RFC 8414 Authorization Server Metadata (/.well-known/oauth-authorization-server)
- OAuth 2.1 Authorization Code + PKCE (S256) flow with CSRF-protected consent form
- Refresh Token rotation and Client Credentials grants
- RFC 7009 Token Revocation
- Stateless HMAC-SHA256 signed JWT-compatible access and refresh tokens so
  sessions survive container restarts in Docker Swarm / Komodo.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlparse, urlunparse

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from pixieset_mcp.config import Settings

MAX_IN_MEMORY_RECORDS = 1024


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _no_store_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
    }
    if extra:
        headers.update(extra)
    return headers


def _html_security_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


def _append_query_params(url: str, params: dict[str, str]) -> str:
    parsed = urlparse(url)
    existing = parse_qsl(parsed.query, keep_blank_values=True)
    existing.extend((k, v) for k, v in params.items() if v is not None)
    return urlunparse(parsed._replace(query=urlencode(existing)))


def _verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    if not (43 <= len(code_verifier) <= 128):
        return False
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed = _b64url_encode(digest)
    return hmac.compare_digest(computed, code_challenge)


def is_redirect_uri_allowed(redirect_uri: str, allowed_patterns: tuple[str, ...]) -> bool:
    """Check redirect_uri against configured exact URIs or safe prefix/port patterns."""
    if not redirect_uri or "#" in redirect_uri:
        return False
    parsed = urlparse(redirect_uri)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        return False
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1"):
        return False

    for pattern in allowed_patterns:
        if pattern == redirect_uri:
            return True
        if pattern.endswith(":*"):
            # Example: http://localhost:* -> matches scheme + hostname with any port
            base = urlparse(pattern[:-2])
            if (
                base.scheme == parsed.scheme
                and base.hostname == parsed.hostname
                and (not base.path or parsed.path.startswith(base.path))
            ):
                return True
        elif pattern.endswith("/*"):
            # Example: https://gemini.google.com/* -> matches scheme + netloc + path prefix
            base = urlparse(pattern[:-1])
            if (
                base.scheme == parsed.scheme
                and base.netloc == parsed.netloc
                and parsed.path.startswith(base.path)
            ):
                return True
    return False


@dataclass
class _PendingConsent:
    client_id: str
    redirect_uri: str
    state: str | None
    scope: str
    code_challenge: str | None
    code_challenge_method: str | None
    expires_at: float


@dataclass
class _AuthorizationCode:
    client_id: str
    redirect_uri: str
    scope: str
    code_challenge: str | None
    code_challenge_method: str | None
    expires_at: float


class OAuthServer:
    """Self-contained OAuth 2.1 authorization server for a single pre-registered client."""

    CONSENT_TTL_SECONDS = 900

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._auth_codes: dict[str, _AuthorizationCode] = {}
        self._revoked_jtis: dict[str, float] = {}

    @property
    def supported_scopes(self) -> tuple[str, ...]:
        if self._settings.allow_writes:
            return ("pixieset:read", "pixieset:write")
        return ("pixieset:read",)

    def _normalize_scope(self, requested: str | None) -> str:
        """Normalize requested OAuth scopes.

        Supports explicit Pixieset scopes (e.g. 'pixieset:read') while tolerating
        standard OIDC scopes (e.g. 'openid email profile') that connectors such as
        the Gemini app may request by default.
        """
        supported = self.supported_scopes
        if not requested or not requested.strip():
            return " ".join(supported)
        tokens = [t.strip() for t in requested.split() if t.strip()]
        pixieset_tokens = [t for t in tokens if t in supported]
        if pixieset_tokens:
            return " ".join(dict.fromkeys(pixieset_tokens))
        return " ".join(supported)

    def _prune(self, now: float) -> None:
        self._auth_codes = {k: v for k, v in self._auth_codes.items() if v.expires_at > now}
        self._revoked_jtis = {k: exp for k, exp in self._revoked_jtis.items() if exp > now}

    def _sign_consent(self, pending: _PendingConsent) -> str:
        payload = {
            "typ": "consent",
            "client_id": pending.client_id,
            "redirect_uri": pending.redirect_uri,
            "state": pending.state,
            "scope": pending.scope,
            "code_challenge": pending.code_challenge,
            "code_challenge_method": pending.code_challenge_method,
            "exp": int(pending.expires_at),
            "nonce": secrets.token_hex(8),
        }
        payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        sig = hmac.new(
            self._settings.token_signing_key,
            f"consent.{payload_b64}".encode("ascii"),
            hashlib.sha256,
        ).digest()
        return f"{payload_b64}.{_b64url_encode(sig)}"

    def _verify_consent(self, token: str, now: float) -> _PendingConsent | None:
        if not token or token.count(".") != 1:
            return None
        payload_b64, sig_b64 = token.split(".", 1)
        expected = _b64url_encode(
            hmac.new(
                self._settings.token_signing_key,
                f"consent.{payload_b64}".encode("ascii"),
                hashlib.sha256,
            ).digest()
        )
        if not hmac.compare_digest(sig_b64, expected):
            return None
        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict) or payload.get("typ") != "consent":
            return None
        exp = payload.get("exp")
        if not isinstance(exp, (int, float)) or exp <= now:
            return None
        client_id = payload.get("client_id")
        redirect_uri = payload.get("redirect_uri")
        scope = payload.get("scope")
        if (
            not isinstance(client_id, str)
            or not hmac.compare_digest(client_id, self._settings.oauth_client_id)
            or not isinstance(redirect_uri, str)
            or not is_redirect_uri_allowed(redirect_uri, self._settings.oauth_allowed_redirect_uris)
            or not isinstance(scope, str)
        ):
            return None
        return _PendingConsent(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=payload.get("state") if isinstance(payload.get("state"), str) else None,
            scope=scope,
            code_challenge=payload.get("code_challenge")
            if isinstance(payload.get("code_challenge"), str)
            else None,
            code_challenge_method=payload.get("code_challenge_method")
            if isinstance(payload.get("code_challenge_method"), str)
            else None,
            expires_at=float(exp),
        )

    def _issue_token(self, *, token_use: str, scope: str, ttl: int) -> str:
        now = int(time.time())
        header = {"alg": "HS256", "typ": "JWT"}
        payload = {
            "iss": self._settings.public_url,
            "aud": self._settings.resource_url,
            "sub": self._settings.oauth_client_id,
            "client_id": self._settings.oauth_client_id,
            "scope": scope,
            "token_use": token_use,
            "iat": now,
            "exp": now + ttl,
            "jti": secrets.token_hex(16),
        }
        header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        signature = hmac.new(self._settings.token_signing_key, signing_input, hashlib.sha256).digest()
        return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"

    def verify_token(self, token: str, *, expected_use: str = "access") -> dict[str, Any] | None:
        """Verify an HMAC-SHA256 signed access or refresh token."""
        if not token or token.count(".") != 2:
            return None
        header_b64, payload_b64, sig_b64 = token.split(".")
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = _b64url_encode(
            hmac.new(self._settings.token_signing_key, signing_input, hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig_b64, expected_sig):
            return None

        try:
            header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return None

        if not isinstance(header, dict) or header.get("alg") != "HS256":
            return None
        if not isinstance(payload, dict):
            return None

        now = time.time()
        exp = payload.get("exp")
        if not isinstance(exp, (int, float)) or exp <= now:
            return None
        if payload.get("iss") != self._settings.public_url:
            return None
        if payload.get("aud") != self._settings.resource_url:
            return None
        if payload.get("token_use") != expected_use:
            return None
        client_id = payload.get("client_id")
        if not isinstance(client_id, str) or not hmac.compare_digest(
            client_id, self._settings.oauth_client_id
        ):
            return None
        jti = payload.get("jti")
        if not isinstance(jti, str) or jti in self._revoked_jtis:
            return None
        return payload

    def _authenticate_client(
        self,
        request: Request,
        form: dict[str, str],
    ) -> tuple[bool, str | None]:
        """Validate client_id and client_secret via HTTP Basic or POST body."""
        basic_id: str | None = None
        basic_secret: str | None = None

        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Basic "):
            encoded = auth_header[6:].strip()
            try:
                decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            except Exception:
                return False, "Malformed Basic authorization header."
            if ":" not in decoded:
                return False, "Malformed Basic authorization header."
            raw_id, raw_secret = decoded.split(":", 1)
            basic_id = unquote_plus(raw_id)
            basic_secret = unquote_plus(raw_secret)

        post_id = form.get("client_id")
        post_secret = form.get("client_secret")

        # Reject duplicate authentication methods with conflicting credentials (RFC 6749 §2.3).
        if basic_id is not None and post_secret is not None:
            return False, "Use either HTTP Basic or form client credentials, not both."

        client_id = basic_id if basic_id is not None else post_id
        client_secret = basic_secret if basic_secret is not None else post_secret

        if not client_id or not client_secret:
            return False, "Missing client_id or client_secret."
        if not hmac.compare_digest(client_id, self._settings.oauth_client_id):
            return False, "Invalid client credentials."
        if not hmac.compare_digest(client_secret, self._settings.oauth_client_secret):
            return False, "Invalid client credentials."
        return True, None

    def _cors_headers_for_origin(self, request: Request, *, allow_any: bool = False) -> dict[str, str]:
        origin = request.headers.get("origin")
        if allow_any:
            return {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "Authorization, Content-Type",
            }
        if origin and origin in self._settings.allowed_origins:
            return {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Authorization, Content-Type",
                "Vary": "Origin",
            }
        return {}

    def protected_resource_metadata(self, request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=self._cors_headers_for_origin(request, allow_any=True))
        return JSONResponse(
            {
                "resource": self._settings.resource_url,
                "authorization_servers": [self._settings.public_url],
                "bearer_methods_supported": ["header"],
                "scopes_supported": list(self.supported_scopes),
            },
            headers=self._cors_headers_for_origin(request, allow_any=True),
        )

    def authorization_server_metadata(self, request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=self._cors_headers_for_origin(request, allow_any=True))
        base = self._settings.public_url
        return JSONResponse(
            {
                "issuer": base,
                "authorization_endpoint": f"{base}/oauth/authorize",
                "token_endpoint": f"{base}/oauth/token",
                "revocation_endpoint": f"{base}/oauth/revoke",
                "response_types_supported": ["code"],
                "grant_types_supported": [
                    "authorization_code",
                    "refresh_token",
                    "client_credentials",
                ],
                "token_endpoint_auth_methods_supported": [
                    "client_secret_basic",
                    "client_secret_post",
                ],
                "code_challenge_methods_supported": ["S256"],
                "scopes_supported": list(self.supported_scopes),
            },
            headers=self._cors_headers_for_origin(request, allow_any=True),
        )

    def _render_consent_page(
        self,
        *,
        form_token: str,
        pending: _PendingConsent,
        error_message: str | None = None,
    ) -> HTMLResponse:
        redirect_host = html.escape(urlparse(pending.redirect_uri).netloc)
        client_id_escaped = html.escape(pending.client_id)
        scope_escaped = html.escape(pending.scope)
        error_html = (
            f'<p class="err">{html.escape(error_message)}</p>' if error_message else ""
        )
        password_html = ""
        if self._settings.oauth_approval_password is not None:
            password_html = (
                '<label for="approval_password">Approval passphrase</label>'
                '<input id="approval_password" name="approval_password" type="password" '
                'autocomplete="current-password" required />'
            )

        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Authorize Pixieset MCP</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; display: grid; place-items: center; min-height: 100vh; }}
    .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 12px; max-width: 440px; width: 100%; padding: 24px; box-sizing: border-box; }}
    h1 {{ font-size: 1.25rem; margin: 0 0 12px; }}
    p {{ color: #cbd5e1; line-height: 1.5; margin: 0 0 12px; }}
    code {{ background: #0f172a; padding: 2px 6px; border-radius: 4px; font-size: 0.9em; }}
    label {{ display: block; margin: 12px 0 6px; font-size: 0.9rem; }}
    input[type="password"] {{ width: 100%; padding: 10px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; box-sizing: border-box; }}
    .err {{ color: #fca5a5; background: #450a0a; border: 1px solid #7f1d1d; padding: 10px; border-radius: 8px; }}
    .actions {{ display: flex; flex-direction: row-reverse; gap: 12px; margin-top: 20px; }}
    button {{ flex: 1; padding: 10px 16px; border-radius: 8px; border: 0; font-weight: 600; cursor: pointer; }}
    .approve {{ background: #2563eb; color: #ffffff; }}
    .deny {{ background: #334155; color: #e2e8f0; }}
  </style>
</head>
<body>
  <main class="card">
    <h1>Authorize Pixieset MCP</h1>
    <p>Client <code>{client_id_escaped}</code> requests access to your Pixieset MCP server.</p>
    <p>Redirect host: <code>{redirect_host}</code></p>
    <p>Scopes: <code>{scope_escaped}</code></p>
    {error_html}
    <form method="post" action="/oauth/authorize">
      <input type="hidden" name="form_token" value="{html.escape(form_token)}" />
      {password_html}
      <div class="actions">
        <button class="approve" type="submit" name="decision" value="approve">Approve</button>
        <button class="deny" type="submit" name="decision" value="deny" formnovalidate>Deny</button>
      </div>
    </form>
  </main>
</body>
</html>"""
        return HTMLResponse(body, status_code=200, headers=_html_security_headers())

    async def handle_authorize(self, request: Request) -> Response:
        now = time.time()
        self._prune(now)

        if request.method == "GET":
            params = request.query_params
            client_id = params.get("client_id", "").strip()
            redirect_uri = params.get("redirect_uri", "").strip()
            response_type = params.get("response_type", "").strip()
            state = params.get("state")
            scope = self._normalize_scope(params.get("scope"))
            code_challenge = params.get("code_challenge", "").strip() or None
            code_challenge_method = params.get("code_challenge_method", "").strip() or None

            if not client_id or not hmac.compare_digest(client_id, self._settings.oauth_client_id):
                return JSONResponse(
                    {"error": "invalid_client", "error_description": "Unknown client_id."},
                    status_code=400,
                    headers=_no_store_headers(),
                )
            if not is_redirect_uri_allowed(redirect_uri, self._settings.oauth_allowed_redirect_uris):
                return JSONResponse(
                    {
                        "error": "invalid_request",
                        "error_description": "redirect_uri is missing or not allowed.",
                    },
                    status_code=400,
                    headers=_no_store_headers(),
                )
            if response_type != "code":
                return RedirectResponse(
                    _append_query_params(
                        redirect_uri,
                        {"error": "unsupported_response_type", "state": state or ""},
                    ),
                    status_code=302,
                    headers=_no_store_headers(),
                )

            if self._settings.oauth_require_pkce and not code_challenge:
                return RedirectResponse(
                    _append_query_params(
                        redirect_uri,
                        {
                            "error": "invalid_request",
                            "error_description": "PKCE code_challenge is required.",
                            **({"state": state} if state else {}),
                        },
                    ),
                    status_code=302,
                    headers=_no_store_headers(),
                )
            if code_challenge:
                method = code_challenge_method or "plain"
                if method != "S256":
                    return RedirectResponse(
                        _append_query_params(
                            redirect_uri,
                            {
                                "error": "invalid_request",
                                "error_description": "Only S256 code_challenge_method is supported.",
                                **({"state": state} if state else {}),
                            },
                        ),
                        status_code=302,
                        headers=_no_store_headers(),
                    )
                code_challenge_method = "S256"

            pending = _PendingConsent(
                client_id=client_id,
                redirect_uri=redirect_uri,
                state=state,
                scope=scope,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                expires_at=now + max(self.CONSENT_TTL_SECONDS, self._settings.oauth_code_ttl),
            )
            form_token = self._sign_consent(pending)
            return self._render_consent_page(form_token=form_token, pending=pending)

        # POST /oauth/authorize
        form_data = await request.form()
        form_token = str(form_data.get("form_token", "")).strip()
        decision = str(form_data.get("decision", "approve")).strip().lower()
        pending = self._verify_consent(form_token, now)
        if not pending:
            return JSONResponse(
                {
                    "error": "invalid_request",
                    "error_description": "Authorization session expired. Restart the OAuth flow.",
                },
                status_code=400,
                headers=_no_store_headers(),
            )

        if decision == "deny":
            query: dict[str, str] = {"error": "access_denied"}
            if pending.state is not None:
                query["state"] = pending.state
            return RedirectResponse(
                _append_query_params(pending.redirect_uri, query),
                status_code=302,
                headers=_no_store_headers(),
            )

        if self._settings.oauth_approval_password is not None:
            supplied_password = str(form_data.get("approval_password", ""))
            if not hmac.compare_digest(supplied_password, self._settings.oauth_approval_password):
                return self._render_consent_page(
                    form_token=form_token,
                    pending=pending,
                    error_message="Invalid approval passphrase.",
                )

        if len(self._auth_codes) >= MAX_IN_MEMORY_RECORDS:
            oldest = min(self._auth_codes, key=lambda k: self._auth_codes[k].expires_at)
            self._auth_codes.pop(oldest, None)

        code = secrets.token_urlsafe(32)
        self._auth_codes[code] = _AuthorizationCode(
            client_id=pending.client_id,
            redirect_uri=pending.redirect_uri,
            scope=pending.scope,
            code_challenge=pending.code_challenge,
            code_challenge_method=pending.code_challenge_method,
            expires_at=now + self._settings.oauth_code_ttl,
        )
        query = {"code": code}
        if pending.state is not None:
            query["state"] = pending.state
        return RedirectResponse(
            _append_query_params(pending.redirect_uri, query),
            status_code=302,
            headers=_no_store_headers(),
        )

    async def handle_token(self, request: Request) -> Response:
        cors = self._cors_headers_for_origin(request)
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors)

        now = time.time()
        self._prune(now)

        raw_form = await request.form()
        form = {k: str(v) for k, v in raw_form.items()}

        ok, auth_err = self._authenticate_client(request, form)
        if not ok:
            headers = _no_store_headers(
                {**cors, "WWW-Authenticate": 'Basic realm="pixieset-mcp"'}
            )
            return JSONResponse(
                {"error": "invalid_client", "error_description": auth_err},
                status_code=401,
                headers=headers,
            )

        grant_type = form.get("grant_type", "").strip()
        if grant_type == "authorization_code":
            code = form.get("code", "").strip()
            redirect_uri = form.get("redirect_uri", "").strip()
            code_verifier = form.get("code_verifier", "").strip()

            record = self._auth_codes.pop(code, None)
            if not record or record.expires_at <= now:
                return JSONResponse(
                    {"error": "invalid_grant", "error_description": "Invalid or expired authorization code."},
                    status_code=400,
                    headers=_no_store_headers(cors),
                )
            if redirect_uri != record.redirect_uri:
                return JSONResponse(
                    {"error": "invalid_grant", "error_description": "redirect_uri does not match."},
                    status_code=400,
                    headers=_no_store_headers(cors),
                )
            if record.code_challenge:
                if not code_verifier or not _verify_pkce_s256(code_verifier, record.code_challenge):
                    return JSONResponse(
                        {"error": "invalid_grant", "error_description": "PKCE verification failed."},
                        status_code=400,
                        headers=_no_store_headers(cors),
                    )

            access_token = self._issue_token(
                token_use="access",
                scope=record.scope,
                ttl=self._settings.oauth_access_token_ttl,
            )
            refresh_token = self._issue_token(
                token_use="refresh",
                scope=record.scope,
                ttl=self._settings.oauth_refresh_token_ttl,
            )
            return JSONResponse(
                {
                    "access_token": access_token,
                    "token_type": "Bearer",
                    "expires_in": self._settings.oauth_access_token_ttl,
                    "refresh_token": refresh_token,
                    "scope": record.scope,
                },
                status_code=200,
                headers=_no_store_headers(cors),
            )

        if grant_type == "refresh_token":
            refresh_token = form.get("refresh_token", "").strip()
            claims = self.verify_token(refresh_token, expected_use="refresh")
            if not claims:
                return JSONResponse(
                    {"error": "invalid_grant", "error_description": "Invalid or expired refresh token."},
                    status_code=400,
                    headers=_no_store_headers(cors),
                )
            scope = str(claims.get("scope") or " ".join(self.supported_scopes))
            access_token = self._issue_token(
                token_use="access",
                scope=scope,
                ttl=self._settings.oauth_access_token_ttl,
            )
            next_refresh = self._issue_token(
                token_use="refresh",
                scope=scope,
                ttl=self._settings.oauth_refresh_token_ttl,
            )
            return JSONResponse(
                {
                    "access_token": access_token,
                    "token_type": "Bearer",
                    "expires_in": self._settings.oauth_access_token_ttl,
                    "refresh_token": next_refresh,
                    "scope": scope,
                },
                status_code=200,
                headers=_no_store_headers(cors),
            )

        if grant_type == "client_credentials":
            scope = self._normalize_scope(form.get("scope"))
            access_token = self._issue_token(
                token_use="access",
                scope=scope,
                ttl=self._settings.oauth_access_token_ttl,
            )
            return JSONResponse(
                {
                    "access_token": access_token,
                    "token_type": "Bearer",
                    "expires_in": self._settings.oauth_access_token_ttl,
                    "scope": scope,
                },
                status_code=200,
                headers=_no_store_headers(cors),
            )

        return JSONResponse(
            {"error": "unsupported_grant_type", "error_description": f"Unsupported grant_type: {grant_type}"},
            status_code=400,
            headers=_no_store_headers(cors),
        )

    async def handle_revoke(self, request: Request) -> Response:
        cors = self._cors_headers_for_origin(request)
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors)

        now = time.time()
        self._prune(now)
        raw_form = await request.form()
        form = {k: str(v) for k, v in raw_form.items()}

        ok, auth_err = self._authenticate_client(request, form)
        if not ok:
            return JSONResponse(
                {"error": "invalid_client", "error_description": auth_err},
                status_code=401,
                headers=_no_store_headers({**cors, "WWW-Authenticate": 'Basic realm="pixieset-mcp"'}),
            )

        token = form.get("token", "").strip()
        for use in ("access", "refresh"):
            claims = self.verify_token(token, expected_use=use)
            if claims:
                jti = claims.get("jti")
                exp = claims.get("exp")
                if isinstance(jti, str) and isinstance(exp, (int, float)):
                    if len(self._revoked_jtis) >= MAX_IN_MEMORY_RECORDS:
                        oldest = min(self._revoked_jtis, key=lambda k: self._revoked_jtis[k])
                        self._revoked_jtis.pop(oldest, None)
                    self._revoked_jtis[jti] = float(exp)
                break

        return Response(status_code=200, headers=_no_store_headers(cors))


class OAuthBearerMiddleware:
    """Protect the MCP Streamable HTTP endpoint with OAuth 2.1 Bearer tokens."""

    PUBLIC_EXACT_PATHS = frozenset(
        {
            "/health",
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
            "/.well-known/oauth-authorization-server",
            "/.well-known/openid-configuration",
            "/oauth/authorize",
            "/oauth/token",
            "/oauth/revoke",
            "/session",
            "/session/login",
            "/session/logout",
            "/session/status",
            "/session/verify",
            "/session/update",
            "/session/sync",
        }
    )

    def __init__(self, app: Any, oauth: OAuthServer, settings: Settings) -> None:
        self.app = app
        self.oauth = oauth
        self.settings = settings

    @staticmethod
    async def _send_json(
        send: Any,
        status: int,
        payload: dict[str, Any],
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
        ]
        if extra_headers:
            headers.extend(extra_headers)
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in self.PUBLIC_EXACT_PATHS:
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        origin = headers.get(b"origin", b"").decode("latin1")
        method = scope.get("method", "").upper()

        if method == "OPTIONS":
            cors_headers: list[tuple[bytes, bytes]] = []
            if origin and origin in self.settings.allowed_origins:
                cors_headers = [
                    (b"access-control-allow-origin", origin.encode("latin1")),
                    (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
                    (b"access-control-allow-headers", b"Authorization, Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version"),
                    (b"vary", b"Origin"),
                ]
            await send({"type": "http.response.start", "status": 204, "headers": cors_headers})
            await send({"type": "http.response.body", "body": b""})
            return

        authorization = headers.get(b"authorization", b"").decode("latin1")
        supplied = ""
        if authorization.startswith("Bearer "):
            supplied = authorization[7:].strip()

        claims = self.oauth.verify_token(supplied, expected_use="access") if supplied else None
        if not claims:
            prm_url = f"{self.settings.public_url}/.well-known/oauth-protected-resource/mcp"
            www_auth = f'Bearer realm="pixieset-mcp", resource_metadata="{prm_url}"'
            extra = [(b"www-authenticate", www_auth.encode("ascii"))]
            if origin and origin in self.settings.allowed_origins:
                extra.extend(
                    [
                        (b"access-control-allow-origin", origin.encode("latin1")),
                        (b"vary", b"Origin"),
                    ]
                )
            await self._send_json(
                send,
                401,
                {
                    "error": "invalid_token",
                    "error_description": "Missing, expired, or invalid Bearer access token.",
                },
                extra,
            )
            return

        await self.app(scope, receive, send)
