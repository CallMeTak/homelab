"""HTTP/MCP server assembly and entrypoint for pixieset-mcp."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

import httpx
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import WebSocketRoute

from pixieset_mcp.browser_auth import BrowserAuthManager
from pixieset_mcp.client import PixiesetClient
from pixieset_mcp.config import Settings
from pixieset_mcp.oauth import OAuthBearerMiddleware, OAuthServer
from pixieset_mcp.tools import register_tools


def create_server(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[Any, MCPServer, PixiesetClient, OAuthServer]:
    """Build the ASGI app, MCPServer, Pixieset client, and OAuth server."""
    client = PixiesetClient(settings, transport=transport)
    oauth = OAuthServer(settings)
    browser_auth = BrowserAuthManager(settings, client)

    async def _keepalive_loop() -> None:
        interval = settings.keepalive_seconds
        try:
            while True:
                await asyncio.sleep(interval)
                await client.keepalive_tick()
        except asyncio.CancelledError:
            return

    @asynccontextmanager
    async def _lifespan(_server: MCPServer):
        keepalive_task: asyncio.Task[None] | None = None
        if settings.keepalive_seconds > 0:
            keepalive_task = asyncio.create_task(_keepalive_loop())
        try:
            yield
        finally:
            if keepalive_task is not None:
                keepalive_task.cancel()
                try:
                    await keepalive_task
                except asyncio.CancelledError:
                    pass
            await browser_auth.aclose()
            await client.aclose()

    mcp = MCPServer(
        "pixieset-mcp",
        instructions=(
            "MCP server for Pixieset Studio (CRM, bookings, invoices, payments, "
            "contracts, questionnaires, conversations, coupons, templates) and "
            "Pixieset Gallery (collections, galleries, downloads, sharing, favorites). "
            "Monetary values use the smallest currency unit (for example, 5000 = $50.00). "
            "If requests return 401, call verify_pixieset_auth and provide the session_login_url "
            "so the user can sign in to refresh the Pixieset session."
        ),
        lifespan=_lifespan,
        log_level=settings.log_level if settings.log_level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "WARNING",
    )

    register_tools(mcp, client, allow_writes=settings.allow_writes)

    @mcp.custom_route("/health", methods=["GET", "HEAD"])
    async def health(request: Request) -> Response:
        if request.method == "HEAD":
            return Response(status_code=200)
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET", "OPTIONS"])
    async def prm_root(request: Request) -> Response:
        return oauth.protected_resource_metadata(request)

    @mcp.custom_route("/.well-known/oauth-protected-resource/mcp", methods=["GET", "OPTIONS"])
    async def prm_mcp(request: Request) -> Response:
        return oauth.protected_resource_metadata(request)

    @mcp.custom_route("/.well-known/oauth-authorization-server", methods=["GET", "OPTIONS"])
    async def as_metadata(request: Request) -> Response:
        return oauth.authorization_server_metadata(request)

    @mcp.custom_route("/.well-known/openid-configuration", methods=["GET", "OPTIONS"])
    async def oidc_metadata(request: Request) -> Response:
        return oauth.authorization_server_metadata(request)

    @mcp.custom_route("/oauth/authorize", methods=["GET", "POST"])
    async def oauth_authorize(request: Request) -> Response:
        return await oauth.handle_authorize(request)

    @mcp.custom_route("/oauth/token", methods=["POST", "OPTIONS"])
    async def oauth_token(request: Request) -> Response:
        return await oauth.handle_token(request)

    @mcp.custom_route("/oauth/revoke", methods=["POST", "OPTIONS"])
    async def oauth_revoke(request: Request) -> Response:
        return await oauth.handle_revoke(request)

    @mcp.custom_route("/session", methods=["GET"])
    async def session_page(request: Request) -> Response:
        return await browser_auth.handle_page(request)

    @mcp.custom_route("/session/login", methods=["POST"])
    async def session_login(request: Request) -> Response:
        return await browser_auth.handle_login(request)

    @mcp.custom_route("/session/logout", methods=["POST"])
    async def session_logout(request: Request) -> Response:
        return await browser_auth.handle_logout(request)

    @mcp.custom_route("/session/status", methods=["GET"])
    async def session_status(request: Request) -> Response:
        return await browser_auth.handle_status(request)

    @mcp.custom_route("/session/start", methods=["POST"])
    async def session_start(request: Request) -> Response:
        return await browser_auth.handle_start(request)

    @mcp.custom_route("/session/stop", methods=["POST"])
    async def session_stop(request: Request) -> Response:
        return await browser_auth.handle_stop(request)

    @mcp.custom_route("/session/capture", methods=["POST"])
    async def session_capture(request: Request) -> Response:
        return await browser_auth.handle_capture(request)

    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(settings.allowed_hosts),
        allowed_origins=list(settings.allowed_origins),
    )

    starlette_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
        host=settings.mcp_host,
    )
    starlette_app.routes.append(WebSocketRoute("/session/ws", endpoint=browser_auth.handle_ws))
    app = OAuthBearerMiddleware(starlette_app, oauth, settings)
    return app, mcp, client, oauth


def main() -> None:
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.WARNING),
        format="%(levelname)s %(name)s: %(message)s",
    )
    # Never log HTTP headers, cookies, or OAuth tokens.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    app, _, _, _ = create_server(settings)
    config = uvicorn.Config(
        app,
        host=settings.mcp_host,
        port=settings.mcp_port,
        log_level=settings.log_level.lower(),
        access_log=False,
        lifespan="on",
        server_header=False,
    )
    uvicorn.Server(config).run()


if __name__ == "__main__":
    main()
