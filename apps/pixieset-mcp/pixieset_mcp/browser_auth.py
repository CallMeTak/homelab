"""On-demand Playwright remote browser sign-in UI for refreshing Pixieset sessions."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.websockets import WebSocket, WebSocketDisconnect

from pixieset_mcp.client import PixiesetClient
from pixieset_mcp.config import Settings

LOG = logging.getLogger("pixieset-mcp.browser_auth")

ADMIN_COOKIE_NAME = "pixieset_mcp_admin"
ADMIN_SESSION_TTL = 900
VIEWPORT_WIDTH = 1280
VIEWPORT_HEIGHT = 800
STUDIO_LOGIN_URL = "https://studio.pixieset.com/login"
GALLERY_LOGIN_URL = "https://galleries.pixieset.com/login"
MAX_FAILED_LOGINS = 10
FAILED_LOGIN_WINDOW_SECONDS = 300

ALLOWED_KEY_NAMES = frozenset(
    {
        "Enter",
        "Backspace",
        "Tab",
        "Escape",
        "Delete",
        "ArrowUp",
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
        "Home",
        "End",
        "PageUp",
        "PageDown",
        "Space",
    }
)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _security_headers(*, allow_inline_script: bool = False) -> dict[str, str]:
    script_src = "script-src 'unsafe-inline'; " if allow_inline_script else ""
    connect_src = "connect-src 'self' ws: wss:; img-src 'self' data:; " if allow_inline_script else ""
    return {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "Content-Security-Policy": (
            f"default-src 'none'; style-src 'unsafe-inline'; {script_src}{connect_src}"
            "form-action 'self'; frame-ancestors 'none'"
        ),
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


def _format_playwright_cookies(cookies: list[dict[str, Any]]) -> str:
    """Format Playwright cookie list into a single HTTP Cookie request header."""
    seen: dict[str, str] = {}
    for cookie in cookies:
        name = str(cookie.get("name") or "").strip()
        value = str(cookie.get("value") or "")
        if name:
            seen[name] = value
    return "; ".join(f"{k}={v}" for k, v in seen.items())


def _is_studio_dashboard_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.hostname != "studio.pixieset.com":
        return False
    path = parsed.path.lower()
    return not path.startswith("/login") and not path.startswith("/logout")


def _is_gallery_dashboard_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.hostname != "galleries.pixieset.com":
        return False
    path = parsed.path.lower()
    return not path.startswith("/login") and not path.startswith("/logout")


class BrowserAuthManager:
    """Manage passphrase-gated /session UI and on-demand Chromium sign-in."""

    def __init__(self, settings: Settings, client: PixiesetClient) -> None:
        self._settings = settings
        self._client = client
        self._lock = asyncio.Lock()
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._cdp: Any = None
        self._started_at = 0.0
        self._last_activity = 0.0
        self._active_ws: WebSocket | None = None
        self._watchdog_task: asyncio.Task[None] | None = None
        self._capturing = False
        self._captured_meta_csrf: dict[str, str] = {"studio": "", "gallery": ""}
        self._failed_logins: list[float] = []

    @property
    def configured(self) -> bool:
        return bool(self._settings.session_admin_password)

    @property
    def browser_running(self) -> bool:
        return self._browser is not None and self._page is not None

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

    def _is_authenticated(self, request: Request | WebSocket) -> bool:
        return self._verify_admin_cookie(request.cookies.get(ADMIN_COOKIE_NAME))

    def _check_rate_limit(self) -> bool:
        now = time.time()
        self._failed_logins = [t for t in self._failed_logins if now - t < FAILED_LOGIN_WINDOW_SECONDS]
        return len(self._failed_logins) < MAX_FAILED_LOGINS

    def _record_failed_login(self) -> None:
        self._failed_logins.append(time.time())

    async def aclose(self) -> None:
        await self.stop_browser()

    async def stop_browser(self) -> None:
        """Close Chromium and Playwright cleanly."""
        async with self._lock:
            await self._stop_browser_locked()

    async def _stop_browser_locked(self) -> None:
        if self._watchdog_task and not self._watchdog_task.done():
            self._watchdog_task.cancel()
        self._watchdog_task = None

        cdp, self._cdp = self._cdp, None
        page, self._page = self._page, None
        context, self._context = self._context, None
        browser, self._browser = self._browser, None
        pw, self._playwright = self._playwright, None
        self._started_at = 0.0
        self._last_activity = 0.0
        self._capturing = False

        for obj, method in (
            (cdp, "detach"),
            (page, "close"),
            (context, "close"),
            (browser, "close"),
            (pw, "stop"),
        ):
            if obj is not None:
                try:
                    await getattr(obj, method)()
                except Exception:
                    pass

    async def _send_ws(self, message: dict[str, Any]) -> None:
        ws = self._active_ws
        if ws is None:
            return
        try:
            await ws.send_json(message)
        except Exception:
            self._active_ws = None

    async def _watchdog_loop(self) -> None:
        try:
            while self.browser_running:
                await asyncio.sleep(5)
                now = time.time()
                if now - self._last_activity > self._settings.browser_session_ttl:
                    await self._send_ws(
                        {"type": "status", "running": False, "message": "Browser closed after inactivity timeout."}
                    )
                    await self.stop_browser()
                    return
                if now - self._started_at > self._settings.browser_session_ttl * 2:
                    await self._send_ws(
                        {"type": "status", "running": False, "message": "Browser reached maximum session lifetime."}
                    )
                    await self.stop_browser()
                    return
        except asyncio.CancelledError:
            return

    async def start_browser(self, *, target: str = "studio") -> dict[str, Any]:
        """Launch Chromium on demand and open the Pixieset login flow."""
        async with self._lock:
            if self.browser_running:
                self._last_activity = time.time()
                url = GALLERY_LOGIN_URL if target == "gallery" else STUDIO_LOGIN_URL
                await self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
                return {"running": True, "url": self._page.url}

            from playwright.async_api import async_playwright

            home_dir = Path("/tmp/chromium-home")
            try:
                (home_dir / ".config").mkdir(parents=True, exist_ok=True)
                (home_dir / ".cache").mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": [
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-crash-reporter",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-blink-features=AutomationControlled",
                ],
                "env": {
                    **os.environ,
                    "HOME": str(home_dir),
                    "TMPDIR": "/tmp",
                    "XDG_CONFIG_HOME": str(home_dir / ".config"),
                    "XDG_CACHE_HOME": str(home_dir / ".cache"),
                    "XDG_DATA_HOME": str(home_dir / ".local/share"),
                },
            }
            executable = self._settings.browser_executable
            if executable and Path(executable).exists():
                launch_kwargs["executable_path"] = executable

            pw = await async_playwright().start()
            try:
                browser = await pw.chromium.launch(**launch_kwargs)
                context = await browser.new_context(
                    viewport={"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                )
                page = await context.new_page()
                cdp = await context.new_cdp_session(page)
            except Exception:
                await pw.stop()
                raise

            self._playwright = pw
            self._browser = browser
            self._context = context
            self._page = page
            self._cdp = cdp
            now = time.time()
            self._started_at = now
            self._last_activity = now

            cdp.on("Page.screencastFrame", self._on_screencast_frame)
            page.on("framenavigated", self._on_frame_navigated)

            await cdp.send(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    "quality": 75,
                    "maxWidth": VIEWPORT_WIDTH,
                    "maxHeight": VIEWPORT_HEIGHT,
                    "everyNthFrame": 1,
                },
            )

            start_url = GALLERY_LOGIN_URL if target == "gallery" else STUDIO_LOGIN_URL
            await page.goto(start_url, wait_until="domcontentloaded", timeout=30000)

            self._watchdog_task = asyncio.create_task(self._watchdog_loop())
            return {"running": True, "url": page.url}

    def _on_screencast_frame(self, params: dict[str, Any]) -> None:
        session_id = params.get("sessionId")
        data = params.get("data")
        cdp = self._cdp
        if cdp is not None and session_id is not None:
            asyncio.create_task(self._ack_and_forward_frame(cdp, session_id, data))

    async def _ack_and_forward_frame(self, cdp: Any, session_id: int, data: str | None) -> None:
        try:
            await cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
        except Exception:
            pass
        if data:
            current_url = self._page.url if self._page else ""
            host = urlparse(current_url).hostname or ""
            await self._send_ws({"type": "frame", "data": data, "host": host})

    def _on_frame_navigated(self, frame: Any) -> None:
        if self._page is None or frame != self._page.main_frame:
            return
        url = frame.url or ""
        if _is_studio_dashboard_url(url) and not self._capturing:
            asyncio.create_task(self._auto_capture_after_studio_login())

    async def _auto_capture_after_studio_login(self) -> None:
        if self._capturing or not self.browser_running:
            return
        self._capturing = True
        try:
            await asyncio.sleep(1.5)
            if not self.browser_running or self._context is None:
                return
            studio_cookies = await self._context.cookies(["https://studio.pixieset.com"])
            has_studio_session = any(
                c.get("name") == "studio_manager_session" for c in studio_cookies
            )
            if not has_studio_session:
                self._capturing = False
                return

            await self._send_ws(
                {
                    "type": "info",
                    "message": "Studio sign-in detected. Completing Gallery SSO and saving cookies...",
                }
            )
            studio_meta_csrf = await self._extract_page_csrf_token(self._page)
            if studio_meta_csrf:
                self._captured_meta_csrf["studio"] = studio_meta_csrf

            # Trigger Gallery SSO in the same browser context so Gallery cookies & CSRF are captured too.
            try:
                gallery_page = await self._context.new_page()
                try:
                    await gallery_page.goto(GALLERY_LOGIN_URL, wait_until="networkidle", timeout=15000)
                    gallery_meta_csrf = await self._extract_page_csrf_token(gallery_page)
                    if gallery_meta_csrf:
                        self._captured_meta_csrf["gallery"] = gallery_meta_csrf
                except Exception:
                    pass
                finally:
                    await gallery_page.close()
            except Exception:
                pass

            result = await self.capture_and_close()
            await self._send_ws({"type": "captured", **result})
        except Exception:
            LOG.warning("Auto-capture after Pixieset login failed.")
            self._capturing = False

    @staticmethod
    async def _extract_page_csrf_token(page: Any) -> str:
        """Read <meta name="csrf-token"> from the active page if present."""
        try:
            value = await page.evaluate(
                """() => {
                    const el = document.querySelector('meta[name="csrf-token"], meta[name="csrf_token"]');
                    return el ? (el.getAttribute('content') || '') : '';
                }"""
            )
            return str(value or "").strip()
        except Exception:
            return ""

    async def capture_and_close(self) -> dict[str, Any]:
        """Extract Pixieset cookies from the browser, verify, persist encrypted, and close Chromium."""
        if not self.browser_running or self._context is None:
            return {"ok": False, "message": "Browser is not running."}

        if self._page is not None:
            current_host = urlparse(self._page.url or "").hostname or ""
            meta_csrf = await self._extract_page_csrf_token(self._page)
            if meta_csrf:
                if current_host == "studio.pixieset.com":
                    self._captured_meta_csrf["studio"] = meta_csrf
                elif current_host == "galleries.pixieset.com":
                    self._captured_meta_csrf["gallery"] = meta_csrf

        studio_cookies = await self._context.cookies(["https://studio.pixieset.com"])
        gallery_cookies = await self._context.cookies(["https://galleries.pixieset.com"])
        studio_header = _format_playwright_cookies(studio_cookies)
        gallery_header = _format_playwright_cookies(gallery_cookies)

        if not studio_header and not gallery_header:
            return {"ok": False, "message": "No Pixieset session cookies found yet. Finish sign-in first."}

        self._client.update_cookies(
            studio_cookie=studio_header or None,
            gallery_cookie=gallery_header or None,
            studio_csrf_token=self._captured_meta_csrf["studio"] or None,
            gallery_csrf_token=self._captured_meta_csrf["gallery"] or None,
        )
        checks = await self._client.keepalive_tick()
        studio_ok = bool(checks.get("studio"))
        gallery_ok = bool(checks.get("gallery"))

        if studio_ok or gallery_ok:
            await self.stop_browser()
            return {
                "ok": True,
                "studio_authenticated": studio_ok,
                "gallery_authenticated": gallery_ok,
                "message": "Session saved and encrypted. Browser closed.",
            }
        return {
            "ok": False,
            "studio_authenticated": False,
            "gallery_authenticated": False,
            "message": "Captured cookies did not pass verification yet. Complete sign-in and try Capture again.",
        }

    # ------------------------------------------------------------------
    # HTTP & WebSocket Handlers
    # ------------------------------------------------------------------

    def _render_login_page(self, *, error_message: str | None = None) -> HTMLResponse:
        err_html = f'<p class="err">{html.escape(error_message)}</p>' if error_message else ""
        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Pixieset MCP Session Sign-In</title>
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
    <p>Enter your admin passphrase to manage the Pixieset session.</p>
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

    def _render_dashboard_page(self) -> HTMLResponse:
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
        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Pixieset MCP Session</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 16px; }}
    .wrap {{ max-width: 1100px; margin: 0 auto; }}
    .bar {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 14px 16px; margin-bottom: 12px; }}
    .badges {{ display: flex; flex-wrap: wrap; gap: 8px; font-size: 0.85rem; }}
    .badge {{ background: #0f172a; border: 1px solid #334155; border-radius: 999px; padding: 4px 10px; }}
    .controls {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    button {{ padding: 8px 14px; border-radius: 8px; border: 0; font-weight: 600; cursor: pointer; background: #334155; color: #f8fafc; }}
    button.primary {{ background: #2563eb; }}
    button.success {{ background: #15803d; }}
    button.danger {{ background: #991b1b; }}
    .status {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 10px 14px; margin-bottom: 12px; font-size: 0.9rem; color: #cbd5e1; }}
    .typebar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }}
    .typebar input {{ flex: 1; min-width: 200px; padding: 9px 12px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; }}
    .stage {{ background: #020617; border: 1px solid #334155; border-radius: 12px; overflow: hidden; display: flex; justify-content: center; }}
    canvas {{ width: 100%; max-width: {VIEWPORT_WIDTH}px; height: auto; display: block; cursor: pointer; touch-action: manipulation; outline: none; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="bar">
      <div class="badges">
        <span class="badge">Studio: <strong id="studioState">{html.escape(studio_state)}</strong></span>
        <span class="badge">Gallery: <strong id="galleryState">{html.escape(gallery_state)}</strong></span>
        <span class="badge">Host: <strong id="hostState">idle</strong></span>
      </div>
      <div class="controls">
        <button class="primary" id="btnStart">Start Pixieset Sign-In</button>
        <button id="btnGallery">Open Gallery Login</button>
        <button class="success" id="btnCapture">Capture Now</button>
        <button class="danger" id="btnStop">Stop Browser</button>
        <form method="post" action="/session/logout" style="display:inline;margin:0">
          <button type="submit">Sign Out</button>
        </form>
      </div>
    </div>

    <div class="status" id="statusMsg">Click "Start Pixieset Sign-In" to launch an on-demand browser, sign in to Pixieset, and capture cookies automatically.</div>

    <div class="typebar">
      <input id="textInput" type="text" placeholder="Type or paste email, password, or 2FA code here (great on mobile)" autocomplete="off" />
      <label style="display:flex;align-items:center;gap:4px;font-size:0.85rem;"><input id="maskToggle" type="checkbox" /> Hide</label>
      <button id="btnSendText">Send Text</button>
      <button id="btnSendEnter">Send + Enter</button>
      <button id="btnBackspace">Backspace</button>
    </div>

    <div class="stage">
      <canvas id="screen" width="{VIEWPORT_WIDTH}" height="{VIEWPORT_HEIGHT}" tabindex="0"></canvas>
    </div>
  </div>

  <script>
    const canvas = document.getElementById("screen");
    const ctx = canvas.getContext("2d");
    const statusMsg = document.getElementById("statusMsg");
    const hostState = document.getElementById("hostState");
    const studioState = document.getElementById("studioState");
    const galleryState = document.getElementById("galleryState");
    const textInput = document.getElementById("textInput");
    const maskToggle = document.getElementById("maskToggle");
    let ws = null;

    maskToggle.addEventListener("change", () => {{
      textInput.type = maskToggle.checked ? "password" : "text";
    }});

    function setStatus(msg) {{ statusMsg.textContent = msg; }}

    function connectWs() {{
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      ws = new WebSocket(proto + "//" + location.host + "/session/ws");
      ws.onmessage = (ev) => {{
        const msg = JSON.parse(ev.data);
        if (msg.type === "frame") {{
          if (msg.host) hostState.textContent = msg.host;
          const img = new Image();
          img.onload = () => ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
          img.src = "data:image/jpeg;base64," + msg.data;
        }} else if (msg.type === "captured") {{
          studioState.textContent = msg.studio_authenticated ? "Authenticated" : "Not verified";
          galleryState.textContent = msg.gallery_authenticated ? "Authenticated" : "Not verified";
          hostState.textContent = "idle";
          setStatus(msg.message || "Session captured.");
        }} else if (msg.type === "info" || msg.type === "status" || msg.type === "error") {{
          setStatus(msg.message || "");
          if (msg.running === false) hostState.textContent = "idle";
        }}
      }};
      ws.onclose = () => {{ ws = null; }};
    }}

    function sendWs(payload) {{
      if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(payload));
    }}

    async function apiPost(path, body) {{
      const res = await fetch(path, {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: body ? JSON.stringify(body) : "{{}}",
      }});
      return res.json();
    }}

    document.getElementById("btnStart").onclick = async () => {{
      setStatus("Starting browser and opening Pixieset login...");
      connectWs();
      const res = await apiPost("/session/start", {{ target: "studio" }});
      if (res.running) setStatus("Browser ready. Click fields on the screen to sign in.");
      else setStatus(res.message || "Failed to start browser.");
    }};

    document.getElementById("btnGallery").onclick = async () => {{
      setStatus("Opening Gallery login...");
      connectWs();
      const res = await apiPost("/session/start", {{ target: "gallery" }});
      if (res.running) setStatus("Gallery login loaded.");
    }};

    document.getElementById("btnCapture").onclick = async () => {{
      setStatus("Capturing and verifying Pixieset cookies...");
      const res = await apiPost("/session/capture");
      if (res.studio_authenticated !== undefined) studioState.textContent = res.studio_authenticated ? "Authenticated" : "Not verified";
      if (res.gallery_authenticated !== undefined) galleryState.textContent = res.gallery_authenticated ? "Authenticated" : "Not verified";
      setStatus(res.message || "Done.");
    }};

    document.getElementById("btnStop").onclick = async () => {{
      await apiPost("/session/stop");
      hostState.textContent = "idle";
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      setStatus("Browser stopped.");
    }};

    function coordsFromEvent(ev) {{
      const rect = canvas.getBoundingClientRect();
      const x = Math.round(((ev.clientX - rect.left) / rect.width) * canvas.width);
      const y = Math.round(((ev.clientY - rect.top) / rect.height) * canvas.height);
      return {{ x, y }};
    }}

    canvas.addEventListener("click", (ev) => {{
      canvas.focus();
      const {{ x, y }} = coordsFromEvent(ev);
      sendWs({{ type: "click", x, y }});
    }});

    canvas.addEventListener("wheel", (ev) => {{
      ev.preventDefault();
      sendWs({{ type: "wheel", deltaX: Math.round(ev.deltaX), deltaY: Math.round(ev.deltaY) }});
    }}, {{ passive: false }});

    canvas.addEventListener("keydown", (ev) => {{
      if (ev.metaKey || ev.ctrlKey) return;
      ev.preventDefault();
      if (ev.key.length === 1) {{
        sendWs({{ type: "text", text: ev.key }});
      }} else {{
        sendWs({{ type: "key", key: ev.key }});
      }}
    }});

    document.getElementById("btnSendText").onclick = () => {{
      if (!textInput.value) return;
      sendWs({{ type: "text", text: textInput.value }});
      textInput.value = "";
    }};

    document.getElementById("btnSendEnter").onclick = () => {{
      if (textInput.value) {{
        sendWs({{ type: "text", text: textInput.value }});
        textInput.value = "";
      }}
      sendWs({{ type: "key", key: "Enter" }});
    }};

    document.getElementById("btnBackspace").onclick = () => {{
      sendWs({{ type: "key", key: "Backspace" }});
    }};

    textInput.addEventListener("keydown", (ev) => {{
      if (ev.key === "Enter") {{
        ev.preventDefault();
        document.getElementById("btnSendEnter").click();
      }}
    }});

    connectWs();
  </script>
</body>
</html>"""
        return HTMLResponse(body, status_code=200, headers=_security_headers(allow_inline_script=True))

    async def handle_page(self, request: Request) -> Response:
        if not self.configured:
            return JSONResponse(
                {
                    "error": "session_ui_disabled",
                    "message": "Set MCP_OAUTH_APPROVAL_PASSWORD or MCP_SESSION_ADMIN_PASSWORD to enable /session.",
                },
                status_code=503,
            )
        if not self._is_authenticated(request):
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
        expected = self._settings.session_admin_password or ""
        if not hmac.compare_digest(supplied, expected):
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
        await self.stop_browser()
        response = RedirectResponse("/session", status_code=303)
        response.delete_cookie(key=ADMIN_COOKIE_NAME, path="/session")
        return response

    async def handle_status(self, request: Request) -> Response:
        if not self._is_authenticated(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse(
            {
                **self._client.get_session_summary(),
                "browser_running": self.browser_running,
            }
        )

    async def handle_start(self, request: Request) -> Response:
        if not self._is_authenticated(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        target = "studio"
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("target") in ("studio", "gallery"):
                target = body["target"]
        except Exception:
            pass
        try:
            info = await self.start_browser(target=target)
            return JSONResponse(info)
        except Exception as exc:
            LOG.warning("Failed to start remote browser: %s", type(exc).__name__)
            return JSONResponse(
                {"running": False, "message": f"Failed to launch Chromium: {type(exc).__name__}"},
                status_code=500,
            )

    async def handle_stop(self, request: Request) -> Response:
        if not self._is_authenticated(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        await self.stop_browser()
        return JSONResponse({"running": False})

    async def handle_capture(self, request: Request) -> Response:
        if not self._is_authenticated(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        result = await self.capture_and_close()
        return JSONResponse(result)

    async def handle_ws(self, websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin", "")
        public_origin = f"{urlparse(self._settings.public_url).scheme}://{urlparse(self._settings.public_url).netloc}"
        if origin and origin != public_origin:
            await websocket.close(code=1008)
            return
        if not self._is_authenticated(websocket):
            await websocket.close(code=1008)
            return

        await websocket.accept()
        self._active_ws = websocket
        if self.browser_running and self._page is not None:
            try:
                shot = await self._page.screenshot(type="jpeg", quality=75)
                host = urlparse(self._page.url or "").hostname or ""
                await websocket.send_json(
                    {
                        "type": "frame",
                        "data": base64.b64encode(shot).decode("ascii"),
                        "host": host,
                    }
                )
            except Exception:
                pass
        try:
            while True:
                msg = await websocket.receive_json()
                if not isinstance(msg, dict) or not self.browser_running or self._page is None:
                    continue
                self._last_activity = time.time()
                mtype = msg.get("type")
                if mtype == "click":
                    x = max(0, min(VIEWPORT_WIDTH, int(msg.get("x", 0))))
                    y = max(0, min(VIEWPORT_HEIGHT, int(msg.get("y", 0))))
                    await self._page.mouse.click(x, y)
                elif mtype == "wheel":
                    dx = max(-2000, min(2000, int(msg.get("deltaX", 0))))
                    dy = max(-2000, min(2000, int(msg.get("deltaY", 0))))
                    await self._page.mouse.wheel(dx, dy)
                elif mtype == "text":
                    text = str(msg.get("text", ""))
                    if text and len(text) <= 512:
                        await self._page.keyboard.insert_text(text)
                elif mtype == "key":
                    key = str(msg.get("key", ""))
                    if key in ALLOWED_KEY_NAMES:
                        await self._page.keyboard.press(key)
        except WebSocketDisconnect:
            pass
        except Exception:
            LOG.warning("Session WebSocket disconnected unexpectedly.")
        finally:
            if self._active_ws is websocket:
                self._active_ws = None
