"""Configuration loading and validation for pixieset-mcp."""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from urllib.parse import urlparse

DEFAULT_STUDIO_BASE_URL = "https://studio.pixieset.com/api/v1"
DEFAULT_GALLERY_BASE_URL = "https://galleries.pixieset.com/api/v1"
DEFAULT_ALLOWED_REDIRECT_URIS = (
    "https://oauth-redirect.googleusercontent.com/*",
    "https://oauth-redirect-sandbox.googleusercontent.com/*",
    "https://oauth-redirect-test.googleusercontent.com/*",
    "https://vertexaisearch.cloud.google.com/oauth-redirect",
    "https://gemini.google.com/*",
    "https://business.gemini.google/*",
    "https://accounts.google.com/*",
    "https://antigravity.google/oauth-callback",
    "http://localhost:*",
    "http://127.0.0.1:*",
)
DEFAULT_ALLOWED_ORIGINS = (
    "https://gemini.google.com",
    "https://business.gemini.google",
    "https://vertexaisearch.cloud.google.com",
)


def _env_required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"missing required environment variable: {name}")
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"invalid boolean for {name}: {raw!r}")


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"invalid integer for {name}: {raw!r}") from exc
    if not (minimum <= value <= maximum):
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"invalid float for {name}: {raw!r}") from exc
    if not (minimum <= value <= maximum):
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _env_csv(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _normalize_public_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError("MCP_PUBLIC_URL must be a valid http(s) URL")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("MCP_PUBLIC_URL must use https except for localhost/127.0.0.1")
    return cleaned


@dataclass(frozen=True)
class Settings:
    """Validated runtime settings for pixieset-mcp."""

    mcp_host: str
    mcp_port: int
    public_url: str
    oauth_client_id: str
    oauth_client_secret: str
    token_signing_key: bytes
    oauth_approval_password: str | None
    oauth_allowed_redirect_uris: tuple[str, ...]
    oauth_access_token_ttl: int
    oauth_refresh_token_ttl: int
    oauth_code_ttl: int
    oauth_require_pkce: bool
    allowed_hosts: tuple[str, ...]
    allowed_origins: tuple[str, ...]
    studio_base_url: str
    gallery_base_url: str
    studio_cookie: str
    gallery_cookie: str
    studio_csrf_token: str
    gallery_csrf_token: str
    api_token: str
    pixieset_email: str
    pixieset_password: str
    allow_writes: bool
    timeout_seconds: float
    log_level: str
    session_file: str | None
    session_admin_password: str | None
    keepalive_seconds: int
    browser_executable: str
    browser_session_ttl: int

    @property
    def resource_url(self) -> str:
        return f"{self.public_url}/mcp"

    @property
    def session_login_url(self) -> str:
        return f"{self.public_url}/session"

    @classmethod
    def from_env(cls) -> Settings:
        """Load settings from environment variables."""
        mcp_host = os.environ.get("MCP_HOST", "0.0.0.0").strip() or "0.0.0.0"
        mcp_port = _env_int("MCP_PORT", 3000, minimum=1, maximum=65535)
        public_url = _normalize_public_url(_env_required("MCP_PUBLIC_URL"))
        oauth_client_id = _env_required("MCP_OAUTH_CLIENT_ID")
        oauth_client_secret = _env_required("MCP_OAUTH_CLIENT_SECRET")

        signing_secret = os.environ.get("MCP_TOKEN_SIGNING_SECRET", "").strip()
        if signing_secret:
            token_signing_key = hashlib.sha256(signing_secret.encode("utf-8")).digest()
        else:
            token_signing_key = hmac.new(
                oauth_client_secret.encode("utf-8"),
                b"pixieset-mcp-token-signing-v1",
                hashlib.sha256,
            ).digest()

        approval_password = os.environ.get("MCP_OAUTH_APPROVAL_PASSWORD", "").strip() or None
        custom_redirects = _env_csv("MCP_OAUTH_ALLOWED_REDIRECT_URIS")
        allowed_redirects = custom_redirects if custom_redirects else DEFAULT_ALLOWED_REDIRECT_URIS

        parsed_public = urlparse(public_url)
        public_host = parsed_public.hostname or ""
        public_netloc = parsed_public.netloc
        base_hosts = [
            public_netloc,
            f"{public_host}:*" if public_host else "",
            "pixieset-mcp",
            "pixieset-mcp:*",
            "localhost",
            "localhost:*",
            "127.0.0.1",
            "127.0.0.1:*",
        ]
        extra_hosts = list(_env_csv("MCP_ALLOWED_HOSTS"))
        allowed_hosts = tuple(dict.fromkeys(h for h in (*base_hosts, *extra_hosts) if h))

        public_origin = f"{parsed_public.scheme}://{parsed_public.netloc}"
        extra_origins = list(_env_csv("MCP_ALLOWED_ORIGINS"))
        allowed_origins = tuple(
            dict.fromkeys(o for o in (public_origin, *DEFAULT_ALLOWED_ORIGINS, *extra_origins) if o)
        )

        shared_cookie = os.environ.get("PIXIESET_COOKIE", "").strip()
        studio_cookie = os.environ.get("PIXIESET_STUDIO_COOKIE", "").strip() or shared_cookie
        gallery_cookie = os.environ.get("PIXIESET_GALLERY_COOKIE", "").strip() or shared_cookie
        legacy_csrf = os.environ.get("PIXIESET_CSRF_TOKEN", "").strip()
        studio_csrf_token = (
            os.environ.get("PIXIESET_STUDIO_CSRF_TOKEN", "").strip() or legacy_csrf
        )
        gallery_csrf_token = os.environ.get("PIXIESET_GALLERY_CSRF_TOKEN", "").strip()

        return cls(
            mcp_host=mcp_host,
            mcp_port=mcp_port,
            public_url=public_url,
            oauth_client_id=oauth_client_id,
            oauth_client_secret=oauth_client_secret,
            token_signing_key=token_signing_key,
            oauth_approval_password=approval_password,
            oauth_allowed_redirect_uris=allowed_redirects,
            oauth_access_token_ttl=_env_int(
                "MCP_OAUTH_ACCESS_TOKEN_TTL", 3600, minimum=60, maximum=86400 * 7
            ),
            oauth_refresh_token_ttl=_env_int(
                "MCP_OAUTH_REFRESH_TOKEN_TTL", 2592000, minimum=300, maximum=86400 * 365
            ),
            oauth_code_ttl=_env_int("MCP_OAUTH_CODE_TTL", 300, minimum=30, maximum=900),
            oauth_require_pkce=_env_bool("MCP_OAUTH_REQUIRE_PKCE", False),
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
            studio_base_url=os.environ.get("PIXIESET_STUDIO_BASE_URL", DEFAULT_STUDIO_BASE_URL)
            .strip()
            .rstrip("/"),
            gallery_base_url=os.environ.get("PIXIESET_GALLERY_BASE_URL", DEFAULT_GALLERY_BASE_URL)
            .strip()
            .rstrip("/"),
            studio_cookie=studio_cookie,
            gallery_cookie=gallery_cookie,
            studio_csrf_token=studio_csrf_token,
            gallery_csrf_token=gallery_csrf_token,
            api_token=os.environ.get("PIXIESET_API_TOKEN", "").strip(),
            pixieset_email=os.environ.get("PIXIESET_EMAIL", "").strip(),
            pixieset_password=os.environ.get("PIXIESET_PASSWORD", "").strip(),
            allow_writes=_env_bool("PIXIESET_ALLOW_WRITES", True),
            timeout_seconds=_env_float("PIXIESET_TIMEOUT_SECONDS", 20.0, minimum=1.0, maximum=120.0),
            log_level=os.environ.get("LOG_LEVEL", "WARNING").strip().upper() or "WARNING",
            session_file=os.environ.get("PIXIESET_SESSION_FILE", "").strip() or None,
            session_admin_password=(
                os.environ.get("MCP_SESSION_ADMIN_PASSWORD", "").strip()
                or approval_password
            ),
            keepalive_seconds=_env_int(
                "PIXIESET_KEEPALIVE_SECONDS", 1800, minimum=0, maximum=86400
            ),
            browser_executable=os.environ.get("PIXIESET_BROWSER_EXECUTABLE", "/usr/bin/chromium").strip()
            or "/usr/bin/chromium",
            browser_session_ttl=_env_int(
                "PIXIESET_BROWSER_SESSION_TTL", 600, minimum=60, maximum=1800
            ),
        )
