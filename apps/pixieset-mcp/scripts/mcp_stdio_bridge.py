"""Local stdio-to-Streamable-HTTP bridge for pixieset-mcp with automatic OAuth token refresh.

Allows local MCP clients (such as Antigravity CLI) that speak stdio to connect to a
remote OAuth 2.1 protected pixieset-mcp deployment using the client_credentials grant,
without manually copying expiring Bearer tokens.

Environment variables:
  PIXIESET_MCP_URL             Base URL (default: https://pixieset-mcp.callmetak.com)
  PIXIESET_MCP_CLIENT_ID       OAuth client ID (required)
  PIXIESET_MCP_CLIENT_SECRET   OAuth client secret (required)
  PIXIESET_MCP_TIMEOUT_SECONDS Request timeout in seconds (default: 60)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from typing import Any

import httpx


def _normalize_base_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    if url.endswith("/mcp"):
        url = url[:-4].rstrip("/")
    return url


def _extract_sse_messages(body: str) -> list[str]:
    """Extract JSON payload lines from a text/event-stream response body."""
    messages: list[str] = []
    data_lines: list[str] = []

    def _flush() -> None:
        if not data_lines:
            return
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if payload:
            messages.append(payload)

    for line in body.splitlines():
        if line == "":
            _flush()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    _flush()
    return messages


class PixiesetMcpBridge:
    """Async bridge forwarding JSON-RPC messages from stdio to remote Streamable HTTP."""

    def __init__(
        self,
        *,
        base_url: str,
        client_id: str,
        client_secret: str,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = _normalize_base_url(base_url)
        self._client_id = client_id
        self._client_secret = client_secret
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._session_id: str | None = None
        self._protocol_version: str | None = None
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=15.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get_access_token(self, *, force_refresh: bool = False) -> str:
        now = time.monotonic()
        if not force_refresh and self._access_token and now < self._token_expires_at - 60.0:
            return self._access_token

        resp = await self._http.post(
            f"{self._base_url}/oauth/token",
            auth=(self._client_id, self._client_secret),
            data={"grant_type": "client_credentials"},
            headers={"Accept": "application/json"},
        )
        if resp.status_code != 200:
            raise RuntimeError(
                f"OAuth token request failed with HTTP {resp.status_code}"
            )
        data = resp.json()
        token = data.get("access_token")
        if not isinstance(token, str) or not token:
            raise RuntimeError("OAuth token response omitted access_token")
        expires_in = data.get("expires_in", 3600)
        ttl = float(expires_in) if isinstance(expires_in, (int, float)) else 3600.0
        self._access_token = token
        self._token_expires_at = now + max(ttl, 60.0)
        return token

    async def forward_line(self, raw_line: str) -> list[str]:
        """Forward a single JSON-RPC line to /mcp and return zero or more JSON lines."""
        line = raw_line.strip()
        if not line:
            return []

        req_id: Any = None
        has_id = False
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                has_id = "id" in parsed
                req_id = parsed.get("id")
                if parsed.get("method") == "initialize":
                    params = parsed.get("params")
                    if isinstance(params, dict) and isinstance(params.get("protocolVersion"), str):
                        self._protocol_version = params["protocolVersion"]
        except json.JSONDecodeError:
            return [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Invalid JSON on stdin"},
                    },
                    separators=(",", ":"),
                )
            ]

        try:
            resp = await self._post_mcp(line, force_refresh=False)
            if resp.status_code == 401:
                resp = await self._post_mcp(line, force_refresh=True)
        except Exception as exc:
            if not has_id:
                return []
            return [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32000, "message": str(exc)},
                    },
                    separators=(",", ":"),
                )
            ]

        session_id = resp.headers.get("mcp-session-id")
        if session_id:
            self._session_id = session_id

        if resp.status_code in (202, 204) or not resp.content:
            return []

        if resp.status_code >= 400:
            if not has_id:
                return []
            return [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32000,
                            "message": f"Remote MCP returned HTTP {resp.status_code}",
                        },
                    },
                    separators=(",", ":"),
                )
            ]

        content_type = resp.headers.get("content-type", "").lower()
        if "text/event-stream" in content_type:
            return _extract_sse_messages(resp.text)

        try:
            body_obj = resp.json()
            if isinstance(body_obj, dict):
                result = body_obj.get("result")
                if isinstance(result, dict) and isinstance(result.get("protocolVersion"), str):
                    self._protocol_version = result["protocolVersion"]
            return [json.dumps(body_obj, separators=(",", ":"))]
        except ValueError:
            text = resp.text.strip()
            return [text] if text else []

    async def _post_mcp(self, body: str, *, force_refresh: bool) -> httpx.Response:
        token = await self._get_access_token(force_refresh=force_refresh)
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        if self._protocol_version:
            headers["MCP-Protocol-Version"] = self._protocol_version

        return await self._http.post(
            f"{self._base_url}/mcp",
            content=body.encode("utf-8"),
            headers=headers,
        )


async def _run_stdio(bridge: PixiesetMcpBridge) -> None:
    loop = asyncio.get_running_loop()
    try:
        while True:
            raw_line = await loop.run_in_executor(None, sys.stdin.readline)
            if not raw_line:
                break
            responses = await bridge.forward_line(raw_line)
            for msg in responses:
                sys.stdout.write(msg + "\n")
                sys.stdout.flush()
    finally:
        await bridge.aclose()


def main() -> int:
    base_url = os.environ.get("PIXIESET_MCP_URL", "https://pixieset-mcp.callmetak.com")
    client_id = os.environ.get("PIXIESET_MCP_CLIENT_ID", "").strip()
    client_secret = os.environ.get("PIXIESET_MCP_CLIENT_SECRET", "").strip()
    timeout = float(os.environ.get("PIXIESET_MCP_TIMEOUT_SECONDS", "60"))

    if not client_id or not client_secret:
        sys.stderr.write(
            "pixieset-mcp bridge error: PIXIESET_MCP_CLIENT_ID and PIXIESET_MCP_CLIENT_SECRET are required.\n"
        )
        return 2

    bridge = PixiesetMcpBridge(
        base_url=base_url,
        client_id=client_id,
        client_secret=client_secret,
        timeout=timeout,
    )
    try:
        asyncio.run(_run_stdio(bridge))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
