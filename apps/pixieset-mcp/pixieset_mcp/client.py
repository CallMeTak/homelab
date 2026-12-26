"""Async HTTP client for Pixieset Studio and Gallery APIs."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from typing import Any, Literal
from urllib.parse import quote, unquote, urlparse

import httpx

from pixieset_mcp.config import Settings
from pixieset_mcp.session_store import EncryptedSessionStore

LOG = logging.getLogger("pixieset-mcp.client")

ApiSurface = Literal["studio", "gallery"]

SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
NUMERIC_ID_RE = re.compile(r"^\d{1,20}$")
DATE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")
YEAR_MONTH_RE = re.compile(r"^\d{4}-\d{1,2}$")
TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+){0,2}$")
CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
CUSTOM_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%,-]*$")

TRANSIENT_STATUSES = frozenset({429, 502, 503, 504})


class PixiesetError(Exception):
    """Structured error raised when a Pixieset API request fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str = "pixieset_error",
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": self.code,
            "message": self.message,
        }
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        if self.details is not None:
            payload["details"] = self.details
        return payload


def validate_prefixed_id(value: str, prefix: str, label: str) -> str:
    """Validate a Pixieset Studio resource ID (prefix + safe alphanumeric token)."""
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned or not cleaned.startswith(prefix):
        raise PixiesetError(
            f"Invalid {label}: must start with '{prefix}'.",
            code="invalid_id_format",
        )
    if not SAFE_SEGMENT_RE.fullmatch(cleaned) or len(cleaned) <= len(prefix) or len(cleaned) > 80:
        raise PixiesetError(
            f"Invalid {label}: contains unsupported characters or invalid length.",
            code="invalid_id_format",
        )
    return cleaned


def validate_numeric_id(value: str | int, label: str) -> str:
    """Validate a numeric Pixieset Gallery resource ID."""
    cleaned = str(value).strip()
    if not NUMERIC_ID_RE.fullmatch(cleaned):
        raise PixiesetError(
            f"Invalid {label}: must be a numeric identifier.",
            code="invalid_id_format",
        )
    return cleaned


def validate_safe_id(value: str, label: str) -> str:
    """Validate a non-empty URL path ID without prefix assumptions."""
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned or not SAFE_SEGMENT_RE.fullmatch(cleaned) or cleaned in (".", ".."):
        raise PixiesetError(
            f"Invalid {label}: must contain only letters, digits, '.', '_', or '-'.",
            code="invalid_id_format",
        )
    return cleaned


def validate_currency(value: str) -> str:
    cleaned = value.strip().lower() if isinstance(value, str) else ""
    if not CURRENCY_RE.fullmatch(cleaned):
        raise PixiesetError(
            "Invalid currency code: expected a 3-letter ISO code such as 'usd' or 'gbp'.",
            code="invalid_currency",
        )
    return cleaned


def validate_date(value: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not DATE_RE.fullmatch(cleaned):
        raise PixiesetError(
            "Invalid date: expected YYYY-MM-DD (or YYYY-M-D).",
            code="invalid_arguments",
        )
    return cleaned


def validate_year_month(value: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not YEAR_MONTH_RE.fullmatch(cleaned):
        raise PixiesetError(
            "Invalid year_month: expected YYYY-MM (or YYYY-M).",
            code="invalid_arguments",
        )
    return cleaned


def validate_timezone(value: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not TIMEZONE_RE.fullmatch(cleaned) or ".." in cleaned:
        raise PixiesetError(
            "Invalid timezone: expected an IANA timezone such as 'America/New_York' or 'Europe/London'.",
            code="invalid_arguments",
        )
    return cleaned


def validate_custom_path(value: str) -> str:
    """Validate a relative Pixieset API path (no scheme, host, traversal, or query string)."""
    cleaned = value.strip() if isinstance(value, str) else ""
    if (
        not cleaned
        or not cleaned.startswith("/")
        or cleaned.startswith("//")
        or ".." in cleaned
        or not CUSTOM_PATH_RE.fullmatch(cleaned)
    ):
        raise PixiesetError(
            (
                "Invalid path: must be a relative path starting with '/' without '..', "
                "hostnames, or query strings (pass query parameters in 'params')."
            ),
            code="invalid_arguments",
        )
    return cleaned


def _extract_xsrf_from_cookie(cookie_header: str, surface: ApiSurface = "studio") -> str:
    """Extract the surface-appropriate XSRF/CSRF cookie value from a Cookie header."""
    if not cookie_header:
        return ""
    parsed: dict[str, str] = {}
    for part in cookie_header.split(";"):
        name, sep, val = part.strip().partition("=")
        if not sep:
            continue
        parsed[name.upper()] = unquote(val.strip())

    # Pixieset Gallery uses GD-XSRF-TOKEN on .galleries.pixieset.com to avoid
    # colliding with Studio's XSRF-TOKEN on .pixieset.com.
    candidates = (
        ("GD-XSRF-TOKEN", "XSRF-TOKEN", "CSRF-TOKEN", "CSRFTOKEN")
        if surface == "gallery"
        else ("XSRF-TOKEN", "CSRF-TOKEN", "CSRFTOKEN")
    )
    for key in candidates:
        if parsed.get(key):
            return parsed[key]
    return ""


def _is_laravel_encrypted_token(token: str) -> bool:
    """Detect Laravel encrypted XSRF-TOKEN cookie payloads (base64 JSON with iv/value/mac)."""
    if not token.startswith("eyJ"):
        return False
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = json.loads(base64.b64decode(padded).decode("utf-8"))
        return isinstance(decoded, dict) and {"iv", "value", "mac"}.issubset(decoded.keys())
    except Exception:
        return False


def _parse_cookie_dict(cookie_header: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in cookie_header.split(";"):
        name, sep, val = part.strip().partition("=")
        if sep and name.strip():
            cookies[name.strip()] = val.strip()
    return cookies


def _format_cookie_dict(cookies: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def _origin_from_api_url(api_url: str) -> str:
    parsed = urlparse(api_url)
    return f"{parsed.scheme}://{parsed.netloc}"


class PixiesetClient:
    """Async client wrapping Pixieset Studio and Gallery v1 APIs."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        session_store: EncryptedSessionStore | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._store = session_store or EncryptedSessionStore(
            settings.session_file, settings.token_signing_key
        )
        stored = self._store.load()
        studio_cookie = (stored.studio_cookie if stored and stored.studio_cookie else "") or settings.studio_cookie
        gallery_cookie = (stored.gallery_cookie if stored and stored.gallery_cookie else "") or settings.gallery_cookie
        self._cookies: dict[ApiSurface, str] = {
            "studio": studio_cookie,
            "gallery": gallery_cookie,
        }
        self._explicit_csrf_tokens: dict[ApiSurface, str] = {
            "studio": settings.studio_csrf_token,
            "gallery": settings.gallery_csrf_token,
        }
        self._captured_csrf_tokens: dict[ApiSurface, str] = {
            "studio": stored.studio_csrf_token if stored else "",
            "gallery": stored.gallery_csrf_token if stored else "",
        }
        self._cookies_updated_at = stored.updated_at if stored else 0.0
        self._last_keepalive_at = 0.0
        self._last_surface_ok: dict[ApiSurface, bool | None] = {
            "studio": None,
            "gallery": None,
        }
        self._reauth_lock = asyncio.Lock()
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.timeout_seconds, connect=min(5.0, settings.timeout_seconds)),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def _persist_cookies(self) -> None:
        try:
            saved = self._store.save(
                studio_cookie=self._cookies["studio"],
                gallery_cookie=self._cookies["gallery"],
                studio_csrf_token=self._captured_csrf_tokens["studio"],
                gallery_csrf_token=self._captured_csrf_tokens["gallery"],
            )
            self._cookies_updated_at = saved.updated_at
        except OSError:
            LOG.warning("Failed to persist encrypted Pixieset session store.")

    def update_cookies(
        self,
        *,
        studio_cookie: str | None = None,
        gallery_cookie: str | None = None,
        studio_csrf_token: str | None = None,
        gallery_csrf_token: str | None = None,
    ) -> None:
        """Hot-reload Studio and/or Gallery cookies and CSRF tokens in memory and persist."""
        changed = False
        if studio_cookie is not None:
            cleaned = studio_cookie.strip()
            if cleaned:
                self._cookies["studio"] = cleaned
                changed = True
        if gallery_cookie is not None:
            cleaned = gallery_cookie.strip()
            if cleaned:
                self._cookies["gallery"] = cleaned
                changed = True
        if studio_csrf_token is not None:
            self._captured_csrf_tokens["studio"] = studio_csrf_token.strip()
            changed = True
        if gallery_csrf_token is not None:
            self._captured_csrf_tokens["gallery"] = gallery_csrf_token.strip()
            changed = True
        if changed:
            self._persist_cookies()

    def get_session_summary(self) -> dict[str, Any]:
        """Return non-secret status metadata about configured Pixieset sessions."""
        return {
            "has_studio_cookie": bool(self._cookies["studio"]),
            "has_gallery_cookie": bool(self._cookies["gallery"]),
            "studio_ok": self._last_surface_ok["studio"],
            "gallery_ok": self._last_surface_ok["gallery"],
            "cookies_updated_at": self._cookies_updated_at or None,
            "last_keepalive_at": self._last_keepalive_at or None,
            "persistent_store_enabled": self._store.enabled,
            "keepalive_seconds": self._settings.keepalive_seconds,
        }

    async def keepalive_tick(self) -> dict[str, bool | None]:
        """Ping active Pixieset surfaces to keep sliding sessions alive and save rotated cookies."""
        results: dict[str, bool | None] = {"studio": None, "gallery": None}
        checks: tuple[tuple[ApiSurface, str], ...] = (
            ("studio", "/notifications/all"),
            ("gallery", "/data/bootstrap"),
        )
        for surface, endpoint in checks:
            if not self._cookies[surface] and not self._settings.api_token:
                self._last_surface_ok[surface] = None
                continue
            try:
                await self.request(surface, "GET", endpoint)
                self._last_surface_ok[surface] = True
                results[surface] = True
            except PixiesetError as exc:
                self._last_surface_ok[surface] = False
                results[surface] = False
                LOG.warning(
                    "Pixieset %s keep-alive failed (%s).",
                    surface,
                    exc.code,
                )
        self._last_keepalive_at = time.time()
        return results

    async def aclose(self) -> None:
        await self._client.aclose()

    def _base_url(self, surface: ApiSurface) -> str:
        return self._settings.studio_base_url if surface == "studio" else self._settings.gallery_base_url

    def _has_credentials(self, surface: ApiSurface) -> bool:
        return bool(
            self._cookies[surface]
            or self._settings.api_token
            or (self._settings.pixieset_email and self._settings.pixieset_password)
        )

    def _headers_for(self, surface: ApiSurface, method: str) -> dict[str, str]:
        headers: dict[str, str] = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        }
        cookie = self._cookies[surface]
        if cookie:
            headers["Cookie"] = cookie
        if self._settings.api_token:
            headers["Authorization"] = f"Bearer {self._settings.api_token}"
        if method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            origin = _origin_from_api_url(self._base_url(surface))
            headers["Content-Type"] = "application/json"
            headers["Origin"] = origin
            headers["Referer"] = f"{origin}/"

            # Per-surface CSRF handling (Studio and Gallery use separate CSRF tokens).
            # Laravel checks X-CSRF-Token (plaintext) BEFORE X-XSRF-TOKEN (encrypted cookie).
            explicit_csrf = self._explicit_csrf_tokens[surface]
            xsrf_cookie = _extract_xsrf_from_cookie(cookie, surface)
            captured_csrf = self._captured_csrf_tokens[surface]

            if explicit_csrf:
                if _is_laravel_encrypted_token(explicit_csrf):
                    headers["X-XSRF-TOKEN"] = unquote(explicit_csrf)
                else:
                    headers["X-CSRF-Token"] = explicit_csrf
            elif xsrf_cookie:
                headers["X-XSRF-TOKEN"] = xsrf_cookie
            elif captured_csrf:
                if _is_laravel_encrypted_token(captured_csrf):
                    headers["X-XSRF-TOKEN"] = unquote(captured_csrf)
                else:
                    headers["X-CSRF-Token"] = captured_csrf
        return headers

    async def _attempt_login(self, surface: ApiSurface) -> bool:
        """Attempt web login when PIXIESET_EMAIL and PIXIESET_PASSWORD are configured."""
        if not (self._settings.pixieset_email and self._settings.pixieset_password):
            return False

        async with self._reauth_lock:
            origin = _origin_from_api_url(self._base_url(surface))
            login_url = f"{origin}/login"
            merged_cookies = _parse_cookie_dict(self._cookies[surface])
            try:
                # Fetch login page first to collect any CSRF cookie.
                preflight = await self._client.get(
                    login_url,
                    headers={"Accept": "text/html,application/json"},
                )
                for k, v in preflight.cookies.items():
                    merged_cookies[k] = v
                headers: dict[str, str] = {"Accept": "application/json, text/html"}
                if merged_cookies:
                    headers["Cookie"] = _format_cookie_dict(merged_cookies)
                explicit_csrf = self._explicit_csrf_tokens[surface]
                xsrf_cookie = _extract_xsrf_from_cookie(headers.get("Cookie", ""), surface)
                if explicit_csrf:
                    if _is_laravel_encrypted_token(explicit_csrf):
                        headers["X-XSRF-TOKEN"] = unquote(explicit_csrf)
                    else:
                        headers["X-CSRF-Token"] = explicit_csrf
                elif xsrf_cookie:
                    headers["X-XSRF-TOKEN"] = xsrf_cookie

                response = await self._client.post(
                    login_url,
                    headers=headers,
                    data={
                        "email": self._settings.pixieset_email,
                        "password": self._settings.pixieset_password,
                    },
                )
            except httpx.HTTPError:
                LOG.warning("Pixieset login request failed due to transport error.")
                return False

            if response.status_code not in (200, 201, 204, 302):
                LOG.warning("Pixieset login failed with HTTP status %s.", response.status_code)
                return False

            for k, v in response.cookies.items():
                merged_cookies[k] = v
            if not merged_cookies:
                return False

            cookie_str = _format_cookie_dict(merged_cookies)
            self._cookies[surface] = cookie_str
            return True

    async def request(
        self,
        surface: ApiSurface,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        """Send an authenticated request to the Pixieset Studio or Gallery API."""
        method_upper = method.upper()
        if not self._has_credentials(surface):
            raise PixiesetError(
                (
                    f"Pixieset {surface} session is not configured. "
                    f"Sign in at {self._settings.session_login_url} to establish a session."
                ),
                status_code=401,
                code="authentication_not_configured",
            )

        if not self._cookies[surface] and not self._settings.api_token:
            await self._attempt_login(surface)

        cleaned_params = (
            {k: v for k, v in params.items() if v is not None} if params else None
        )
        normalized_path = path if path.startswith("/") else f"/{path}"
        if normalized_path.startswith("/api/"):
            url = f"{_origin_from_api_url(self._base_url(surface))}{normalized_path}"
        else:
            url = f"{self._base_url(surface)}{normalized_path}"

        reauthenticated = False
        max_attempts = 3 if method_upper == "GET" else 1

        for attempt in range(1, max_attempts + 1):
            headers = self._headers_for(surface, method_upper)
            try:
                response = await self._client.request(
                    method_upper,
                    url,
                    headers=headers,
                    params=cleaned_params,
                    json=json_body,
                )
            except httpx.TimeoutException as exc:
                if attempt < max_attempts:
                    await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                    continue
                raise PixiesetError(
                    "Request to Pixieset timed out.",
                    code="upstream_timeout",
                ) from exc
            except httpx.HTTPError as exc:
                if attempt < max_attempts:
                    await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                    continue
                raise PixiesetError(
                    "Network error communicating with Pixieset.",
                    code="upstream_network_error",
                ) from exc

            # Merge any refreshed Set-Cookie headers from Pixieset and persist.
            if response.cookies:
                existing = _parse_cookie_dict(self._cookies[surface])
                updated = False
                for k, v in response.cookies.items():
                    if existing.get(k) != v:
                        existing[k] = v
                        updated = True
                if updated:
                    self._cookies[surface] = _format_cookie_dict(existing)
                    self._persist_cookies()

            if response.status_code == 401 and not reauthenticated:
                reauthenticated = True
                if await self._attempt_login(surface):
                    continue

            if response.status_code in TRANSIENT_STATUSES and attempt < max_attempts:
                await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                continue

            return self._parse_response(response, surface)

        raise PixiesetError("Pixieset request failed after retries.", code="upstream_error")

    def _parse_response(self, response: httpx.Response, surface: ApiSurface) -> Any:
        status = response.status_code
        if status == 204:
            self._last_surface_ok[surface] = True
            return {"ok": True, "status_code": 204}

        content_type = response.headers.get("content-type", "").lower()
        body: Any
        if "json" in content_type or response.text.lstrip().startswith(("{", "[")):
            try:
                body = response.json()
            except ValueError:
                body = {"raw_text": response.text[:1000]}
        else:
            body = {"raw_text": response.text[:1000]}

        if 200 <= status < 300:
            self._last_surface_ok[surface] = True
            return body

        message = f"Pixieset {surface} API returned HTTP {status}."
        code = f"http_{status}"
        details: Any = None

        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                code = str(err.get("code") or code)
                message = str(err.get("message") or message)
                details = err.get("details")
            else:
                if isinstance(body.get("code"), str):
                    code = body["code"]
                if isinstance(body.get("message"), str):
                    message = body["message"]
                elif isinstance(err, str):
                    message = err
                if "details" in body:
                    details = body["details"]

        if status == 401:
            self._last_surface_ok[surface] = False
            code = "authentication_required"
            message = (
                f"Pixieset {surface} session expired or invalid (HTTP 401). "
                f"Sign in at {self._settings.session_login_url} to refresh your session."
            )
        elif status == 403:
            code = "forbidden"

        raise PixiesetError(message, status_code=status, code=code, details=details)

    @staticmethod
    def encode_segment(segment: str) -> str:
        return quote(segment, safe="")
