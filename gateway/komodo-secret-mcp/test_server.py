"""Focused tests for the write-only secret provisioner."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

os.environ.update(
    {
        "KOMODO_ADDRESS": "http://127.0.0.1:0",
        "KOMODO_API_KEY": "test-key",
        "KOMODO_API_SECRET": "test-secret",
        "MCP_BEARER_TOKENS": "inbound-token",
    }
)

import server  # noqa: E402


class FakeKomodo:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.response_status = 200
        self.response_body: dict | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("content-length", "0"))
                raw = self.rfile.read(length)
                body = json.loads(raw)
                outer.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                if outer.response_status == 200 and outer.response_body is not None:
                    payload = outer.response_body
                else:
                    payload = {"error": "fake"}
                data = json.dumps(payload).encode()
                self.send_response(outer.response_status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> str:
        if not self.thread.is_alive():
            self.thread.start()
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def fake():
    k = FakeKomodo()
    old_address = server.KOMODO_ADDRESS
    server.KOMODO_ADDRESS = k.start()
    yield k
    server.KOMODO_ADDRESS = old_address
    k.stop()


def test_creates_secret_and_never_returns_value(fake):
    fake.response_body = {"name": "HOMARR_SECRET_ENCRYPTION_KEY", "is_secret": True, "value": "SHOULD_NOT_LEAVE"}
    result = run(server.generate_secret("homarr", "HOMARR_SECRET_ENCRYPTION_KEY", "hex64"))
    assert result == {
        "created": True,
        "status": "created",
        "stack": "homarr",
        "variable": "HOMARR_SECRET_ENCRYPTION_KEY",
        "format": "hex64",
        "is_secret": True,
    }
    assert "SHOULD_NOT_LEAVE" not in json.dumps(result)
    sent = fake.requests[0]["body"]
    assert sent["type"] == "CreateVariable"
    params = sent["params"]
    assert params["name"] == "HOMARR_SECRET_ENCRYPTION_KEY"
    assert params["is_secret"] is True
    assert len(params["value"]) == 64
    assert params["value"] not in json.dumps(result)
    assert fake.requests[0]["headers"]["x-api-key"] == "test-key"
    assert fake.requests[0]["headers"]["x-api-secret"] == "test-secret"


def test_duplicate_is_reported_without_overwrite(fake):
    fake.response_status = 409
    result = run(server.generate_secret("homarr", "HOMARR_SECRET_ENCRYPTION_KEY", "hex64"))
    assert result["created"] is False
    assert result["status"] == "already_exists"
    assert "value" not in result
    assert len(fake.requests) == 1


def test_formats(fake):
    fake.response_body = {"name": "X_KEY", "is_secret": True}
    assert len(fake.requests) == 0
    for fmt, expected in (("hex64", 64), ("hex32", 32)):
        fake.requests.clear()
        result = run(server.generate_secret("demo", "X_KEY", fmt))
        assert result["status"] == "created"
        value = fake.requests[0]["body"]["params"]["value"]
        assert len(value) == expected
        assert value not in json.dumps(result)
    fake.requests.clear()
    result = run(server.generate_secret("demo", "X_KEY", "base64url"))
    value = fake.requests[0]["body"]["params"]["value"]
    assert len(value) == 43
    assert value not in json.dumps(result)


def test_validation(fake):
    assert run(server.generate_secret("Bad Stack", "X_KEY", "hex64"))["status"] == "invalid_arguments"
    assert run(server.generate_secret("demo", "lower_key", "hex64"))["status"] == "invalid_arguments"
    assert not fake.requests
