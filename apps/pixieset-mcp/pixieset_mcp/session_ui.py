"""Passphrase-protected /session UI and /session/sync API for Pixieset cookie sync."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import time
from typing import Any

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from pixieset_mcp.client import PixiesetClient
from pixieset_mcp.config import Settings

ADMIN_COOKIE_NAME = "pixieset_mcp_admin"
ADMIN_SESSION_TTL = 900
MAX_FAILED_LOGINS = 10
FAILED_LOGIN_WINDOW_SECONDS = 300


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _security_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "Content-Security-Policy": (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "form-action 'self'; frame-ancestors 'none'"
        ),
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


class SessionManager:
    """Manage passphrase-gated /session UI and 1-click extension /session/sync endpoint."""

    def __init__(self, settings: Settings, client: PixiesetClient) -> None:
        self._settings = settings
        self._client = client
        self._failed_logins: list[float] = []

    @property
    def configured(self) -> bool:
        return bool(self._settings.session_admin_password)

    def _sign_admin_cookie(self) -> str:
        payload = {
            "typ": "session_admin",
            "exp": int(time.time()) + ADMIN_SESSION_TTL,
            "nonce": secrets.token_hex(8),
        }
        payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        sig = hmac.new(
            self._settings.token_signing_key,
            f"session_admin.{payload_b64}".encode("ascii"),
            hashlib.sha256,
        ).digest()
        return f"{payload_b64}.{_b64url_encode(sig)}"

    def _verify_admin_cookie(self, token: str | None) -> bool:
        if not self.configured or not token or token.count(".") != 1:
            return False
        payload_b64, sig_b64 = token.split(".", 1)
        expected = _b64url_encode(
            hmac.new(
                self._settings.token_signing_key,
                f"session_admin.{payload_b64}".encode("ascii"),
                hashlib.sha256,
            ).digest()
        )
        if not hmac.compare_digest(sig_b64, expected):
            return False
        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return False
        if not isinstance(payload, dict) or payload.get("typ") != "session_admin":
            return False
        exp = payload.get("exp")
        return isinstance(exp, (int, float)) and exp > time.time()

    def _check_rate_limit(self) -> bool:
        now = time.time()
        self._failed_logins = [t for t in self._failed_logins if now - t < FAILED_LOGIN_WINDOW_SECONDS]
        return len(self._failed_logins) < MAX_FAILED_LOGINS

    def _record_failed_login(self) -> None:
        self._failed_logins.append(time.time())

    def _check_passphrase(self, supplied: str) -> bool:
        expected = self._settings.session_admin_password or ""
        return bool(expected) and hmac.compare_digest(supplied, expected)

    def _is_cookie_authenticated(self, request: Request) -> bool:
        return self._verify_admin_cookie(request.cookies.get(ADMIN_COOKIE_NAME))

    def _is_api_authenticated(self, request: Request) -> tuple[bool, int, str]:
        if not self.configured:
            return (
                False,
                503,
                "Set MCP_OAUTH_APPROVAL_PASSWORD or MCP_SESSION_ADMIN_PASSWORD to enable /session.",
            )
        if self._is_cookie_authenticated(request):
            return True, 200, ""
        supplied = request.headers.get("x-session-passphrase", "")
        if not supplied:
            return False, 401, "Missing admin session cookie or X-Session-Passphrase header."
        if not self._check_rate_limit():
            return False, 429, "Too many failed attempts. Wait 5 minutes."
        if not self._check_passphrase(supplied):
            self._record_failed_login()
            return False, 401, "Invalid admin passphrase."
        return True, 200, ""

    def _render_login_page(self, *, error_message: str | None = None) -> HTMLResponse:
        err_html = f'<p class="err">{html.escape(error_message)}</p>' if error_message else ""
        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Pixieset MCP Session</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; display: grid; place-items: center; min-height: 100vh; }}
    .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 12px; max-width: 420px; width: 100%; padding: 24px; box-sizing: border-box; }}
    h1 {{ font-size: 1.25rem; margin: 0 0 12px; }}
    p {{ color: #cbd5e1; line-height: 1.5; margin: 0 0 14px; }}
    label {{ display: block; margin: 12px 0 6px; font-size: 0.9rem; }}
    input[type="password"] {{ width: 100%; padding: 10px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; box-sizing: border-box; }}
    button {{ width: 100%; margin-top: 16px; padding: 10px 16px; border-radius: 8px; border: 0; font-weight: 600; cursor: pointer; background: #2563eb; color: #ffffff; }}
    .err {{ color: #fca5a5; background: #450a0a; border: 1px solid #7f1d1d; padding: 10px; border-radius: 8px; }}
  </style>
</head>
<body>
  <main class="card">
    <h1>Pixieset MCP Session Manager</h1>
    <p>Enter your admin passphrase to view session status or update Pixieset cookies.</p>
    {err_html}
    <form method="post" action="/session/login">
      <label for="passphrase">Admin passphrase</label>
      <input id="passphrase" name="passphrase" type="password" autocomplete="current-password" required autofocus />
      <button type="submit">Continue</button>
    </form>
  </main>
</body>
</html>"""
        return HTMLResponse(body, status_code=200, headers=_security_headers())

    def _render_dashboard_page(self, *, notice: str | None = None, is_error: bool = False) -> HTMLResponse:
        summary = self._client.get_session_summary()
        studio_state = (
            "Authenticated"
            if summary["studio_ok"] is True
            else ("Expired / Failed" if summary["studio_ok"] is False else ("Cookie loaded" if summary["has_studio_cookie"] else "Not set"))
        )
        gallery_state = (
            "Authenticated"
            if summary["gallery_ok"] is True
            else ("Expired / Failed" if summary["gallery_ok"] is False else ("Cookie loaded" if summary["has_gallery_cookie"] else "Not set"))
        )
        notice_class = "err" if is_error else "ok"
        notice_html = f'<p class="{notice_class}">{html.escape(notice)}</p>' if notice else ""
        keepalive_min = summary["keepalive_seconds"] // 60 if summary["keepalive_seconds"] else 0

        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Pixieset MCP Session</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; }}
    .wrap {{ max-width: 680px; margin: 0 auto; }}
    .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 20px; margin-bottom: 16px; }}
    h1 {{ font-size: 1.25rem; margin: 0 0 12px; }}
    h2 {{ font-size: 1.05rem; margin: 0 0 10px; }}
    p {{ color: #cbd5e1; line-height: 1.5; margin: 0 0 12px; }}
    .badges {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; font-size: 0.9rem; }}
    .badge {{ background: #0f172a; border: 1px solid #334155; border-radius: 999px; padding: 5px 12px; }}
    .row {{ display: flex; flex-wrap: wrap; gap: 10px; }}
    label {{ display: block; margin: 12px 0 6px; font-size: 0.9rem; }}
    textarea, input[type="text"] {{ width: 100%; padding: 10px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; font-family: ui-monospace, monospace; font-size: 0.85rem; }}
    button {{ padding: 9px 16px; border-radius: 8px; border: 0; font-weight: 600; cursor: pointer; background: #334155; color: #f8fafc; }}
    button.primary {{ background: #2563eb; }}
    .ok {{ color: #bbf7d0; background: #052e16; border: 1px solid #166534; padding: 10px; border-radius: 8px; }}
    .err {{ color: #fca5a5; background: #450a0a; border: 1px solid #7f1d1d; padding: 10px; border-radius: 8px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <h1>Pixieset MCP Session</h1>
      <div class="badges">
        <span class="badge">Studio: <strong>{html.escape(studio_state)}</strong></span>
        <span class="badge">Gallery: <strong>{html.escape(gallery_state)}</strong></span>
        <span class="badge">Keep-alive: <strong>{keepalive_min} min</strong></span>
        <span class="badge">Encrypted volume: <strong>{"Enabled" if summary["persistent_store_enabled"] else "Disabled"}</strong></span>
      </div>
      {notice_html}
      <div class="row">
        <form method="post" action="/session/verify" style="margin:0">
          <button class="primary" type="submit">Verify Session Now</button>
        </form>
        <form method="post" action="/session/logout" style="margin:0">
          <button type="submit">Sign Out</button>
        </form>
      </div>
    </div>

    <div class="card">
      <h2>1-Click Browser Extension (Recommended for Google OAuth)</h2>
      <p>Use the unpacked Chrome/Edge extension in <code>apps/pixieset-mcp/extension/</code> to sync both Studio and Gallery HttpOnly cookies and CSRF tokens to <code>{html.escape(self._settings.public_url)}/session/sync</code> in one click.</p>
    </div>

    <div class="card">
      <h2>Manual Cookie Update (Fallback)</h2>
      <p>Paste updated request cookies below to hot-reload and save them encrypted without editing Komodo Variables. Leave a field blank to keep its current value.</p>
      <form method="post" action="/session/update">
        <label for="studio_cookie">Studio Cookie header (<code>studio.pixieset.com</code>)</label>
        <textarea id="studio_cookie" name="studio_cookie" rows="3" placeholder="XSRF-TOKEN=...; studio_manager_session=..."></textarea>
        <label for="gallery_cookie">Gallery Cookie header (<code>galleries.pixieset.com</code>)</label>
        <textarea id="gallery_cookie" name="gallery_cookie" rows="3" placeholder="XSRF-TOKEN=...; ..."></textarea>
        <label for="studio_csrf_token">Studio CSRF token (optional; leave blank to use Studio XSRF-TOKEN cookie)</label>
        <input id="studio_csrf_token" name="studio_csrf_token" type="text" autocomplete="off" />
        <label for="gallery_csrf_token">Gallery CSRF token (optional; leave blank to use Gallery XSRF-TOKEN cookie)</label>
        <input id="gallery_csrf_token" name="gallery_csrf_token" type="text" autocomplete="off" />
        <div style="margin-top:14px">
          <button class="primary" type="submit">Save and Verify</button>
        </div>
      </form>
    </div>
  </div>
</body>
</html>"""
        return HTMLResponse(body, status_code=200, headers=_security_headers())

    async def handle_page(self, request: Request) -> Response:
        if not self.configured:
            return JSONResponse(
                {
                    "error": "session_ui_disabled",
                    "message": "Set MCP_OAUTH_APPROVAL_PASSWORD or MCP_SESSION_ADMIN_PASSWORD to enable /session.",
                },
                status_code=503,
            )
        if not self._is_cookie_authenticated(request):
            return self._render_login_page()
        return self._render_dashboard_page()

    async def handle_login(self, request: Request) -> Response:
        if not self.configured:
            return JSONResponse({"error": "session_ui_disabled"}, status_code=503)
        if not self._check_rate_limit():
            return self._render_login_page(
                error_message="Too many failed attempts. Wait 5 minutes before trying again."
            )
        form = await request.form()
        supplied = str(form.get("passphrase", ""))
        if not self._check_passphrase(supplied):
            self._record_failed_login()
            return self._render_login_page(error_message="Invalid admin passphrase.")

        response = RedirectResponse("/session", status_code=303)
        response.set_cookie(
            key=ADMIN_COOKIE_NAME,
            value=self._sign_admin_cookie(),
            max_age=ADMIN_SESSION_TTL,
            httponly=True,
            secure=self._settings.public_url.startswith("https://"),
            samesite="strict",
            path="/session",
        )
        return response

    async def handle_logout(self, request: Request) -> Response:
        response = RedirectResponse("/session", status_code=303)
        response.delete_cookie(key=ADMIN_COOKIE_NAME, path="/session")
        return response

    async def handle_status(self, request: Request) -> Response:
        ok, status_code, message = self._is_api_authenticated(request)
        if not ok:
            return JSONResponse({"error": "unauthorized", "message": message}, status_code=status_code)
        return JSONResponse(self._client.get_session_summary())

    async def handle_verify(self, request: Request) -> Response:
        ok, status_code, message = self._is_api_authenticated(request)
        if not ok:
            return JSONResponse({"error": "unauthorized", "message": message}, status_code=status_code)
        checks = await self._client.keepalive_tick()
        accept = request.headers.get("accept", "")
        if "text/html" in accept and not request.headers.get("x-session-passphrase"):
            studio_txt = "OK" if checks.get("studio") else "Failed"
            gallery_txt = "OK" if checks.get("gallery") else "Failed"
            return self._render_dashboard_page(
                notice=f"Verification complete. Studio: {studio_txt}, Gallery: {gallery_txt}.",
                is_error=not (checks.get("studio") or checks.get("gallery")),
            )
        return JSONResponse(
            {
                "ok": bool(checks.get("studio") or checks.get("gallery")),
                "studio_authenticated": checks.get("studio"),
                "gallery_authenticated": checks.get("gallery"),
                "session": self._client.get_session_summary(),
            }
        )

    async def handle_update_form(self, request: Request) -> Response:
        if not self.configured:
            return JSONResponse({"error": "session_ui_disabled"}, status_code=503)
        if not self._is_cookie_authenticated(request):
            return RedirectResponse("/session", status_code=303)
        form = await request.form()
        studio_cookie = str(form.get("studio_cookie", "")).strip() or None
        gallery_cookie = str(form.get("gallery_cookie", "")).strip() or None
        studio_csrf = str(form.get("studio_csrf_token", "")).strip() or None
        gallery_csrf = str(form.get("gallery_csrf_token", "")).strip() or None
        if not any((studio_cookie, gallery_cookie, studio_csrf, gallery_csrf)):
            return self._render_dashboard_page(
                notice="Enter at least one cookie or CSRF value.", is_error=True
            )
        self._client.update_cookies(
            studio_cookie=studio_cookie,
            gallery_cookie=gallery_cookie,
            studio_csrf_token=studio_csrf,
            gallery_csrf_token=gallery_csrf,
        )
        checks = await self._client.keepalive_tick()
        studio_txt = "OK" if checks.get("studio") else ("Not set" if checks.get("studio") is None else "Failed")
        gallery_txt = "OK" if checks.get("gallery") else ("Not set" if checks.get("gallery") is None else "Failed")
        return self._render_dashboard_page(
            notice=f"Saved encrypted session. Studio: {studio_txt}, Gallery: {gallery_txt}.",
            is_error=not (checks.get("studio") or checks.get("gallery")),
        )

    async def handle_sync(self, request: Request) -> Response:
        """Accept JSON cookies + per-surface CSRF tokens from the 1-click browser extension."""
        ok, status_code, message = self._is_api_authenticated(request)
        if not ok:
            return JSONResponse({"ok": False, "error": "unauthorized", "message": message}, status_code=status_code)
        try:
            body: Any = await request.json()
        except Exception:
            return JSONResponse(
                {"ok": False, "error": "invalid_request", "message": "Expected JSON request body."},
                status_code=400,
            )
        if not isinstance(body, dict):
            return JSONResponse(
                {"ok": False, "error": "invalid_request", "message": "Expected JSON object."},
                status_code=400,
            )

        studio_cookie = str(body.get("studio_cookie") or "").strip() or None
        gallery_cookie = str(body.get("gallery_cookie") or "").strip() or None
        studio_csrf = str(body.get("studio_csrf_token") or "").strip()
        gallery_csrf = str(body.get("gallery_csrf_token") or "").strip()

        if not studio_cookie and not gallery_cookie:
            return JSONResponse(
                {
                    "ok": False,
                    "error": "invalid_request",
                    "message": "Provide studio_cookie and/or gallery_cookie.",
                },
                status_code=400,
            )

        self._client.update_cookies(
            studio_cookie=studio_cookie,
            gallery_cookie=gallery_cookie,
            studio_csrf_token=studio_csrf if "studio_csrf_token" in body else None,
            gallery_csrf_token=gallery_csrf if "gallery_csrf_token" in body else None,
        )
        checks = await self._client.keepalive_tick()
        studio_ok = bool(checks.get("studio"))
        gallery_ok = bool(checks.get("gallery"))
        return JSONResponse(
            {
                "ok": studio_ok or gallery_ok,
                "studio_authenticated": studio_ok,
                "gallery_authenticated": gallery_ok,
                "session": self._client.get_session_summary(),
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )
