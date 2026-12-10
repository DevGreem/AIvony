"""Offline tests for the local-only server guard.

The security module uses only the standard library, so these tests run without
the optional ``ui`` extra. They exercise the ASGI middleware directly and do
not start NiceGUI.
"""

from __future__ import annotations

import asyncio
from typing import Any, cast

import httpx

from aivony.ui.security import (
    COOKIE_NAME,
    LocalOnlyMiddleware,
    Message,
    Receive,
    Scope,
    Send,
    allowed_hosts,
    auth_path,
    auth_url,
    choose_port,
    cookie_matches,
    is_loopback_bind,
)

_TOKEN = "test-token-123"


async def _ok_app(scope: Scope, receive: Receive, send: Send) -> None:
    """Minimal ASGI app that returns 200 ok."""
    del scope, receive
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


async def _receive() -> Message:
    """Minimal ASGI receive for HTTP tests."""
    return {"type": "http.request", "body": b"", "more_body": False}


def _middleware() -> LocalOnlyMiddleware:
    """Build the guard for 127.0.0.1:8080."""
    return LocalOnlyMiddleware(
        _ok_app,
        token=_TOKEN,
        allowed_hosts=allowed_hosts("127.0.0.1", 8080),
    )


def _client(middleware: LocalOnlyMiddleware, host: str) -> httpx.AsyncClient:
    """Build an async client over the ASGI middleware."""
    transport = httpx.ASGITransport(app=cast(Any, middleware))
    return httpx.AsyncClient(transport=transport, base_url=f"http://{host}:8080")


def test_allowed_hosts_cover_loopback_only() -> None:
    hosts = allowed_hosts("127.0.0.1", 8080)

    assert "127.0.0.1:8080" in hosts
    assert "localhost:8080" in hosts
    assert "[::1]:8080" in hosts
    assert "evil.example:8080" not in hosts


def test_public_bind_allowlist_includes_the_bind_address() -> None:
    hosts = allowed_hosts("192.0.2.10", 8080)

    assert "192.0.2.10:8080" in hosts
    assert "127.0.0.1:8080" in hosts
    assert "evil.example:8080" not in hosts


def test_choose_port_returns_a_real_free_port() -> None:
    port = choose_port("127.0.0.1", 0)

    assert port > 0
    assert choose_port("127.0.0.1", 8123) == 8123


def test_auth_url_uses_loopback_and_quotes_the_token() -> None:
    url = auth_url("0.0.0.0", 8080, "a/b c")

    assert url == "http://127.0.0.1:8080/__aivony/auth?token=a%2Fb%20c"
    assert auth_url("::1", 8080, "token").startswith("http://[::1]:8080/")
    assert auth_path("a/b c") == "/__aivony/auth?token=a%2Fb%20c"


def test_loopback_bind_recognizes_the_default() -> None:
    assert is_loopback_bind("127.0.0.1")
    assert is_loopback_bind("localhost")
    assert is_loopback_bind("::1")
    assert not is_loopback_bind("0.0.0.0")
    assert not is_loopback_bind("192.168.1.5")


def test_cookie_matches_only_the_exact_session_token() -> None:
    assert cookie_matches(f"other=1; {COOKIE_NAME}={_TOKEN}", COOKIE_NAME, _TOKEN)
    assert not cookie_matches(f"{COOKIE_NAME}=wrong", COOKIE_NAME, _TOKEN)
    assert not cookie_matches(None, COOKIE_NAME, _TOKEN)
    assert not cookie_matches("not-a-cookie", COOKIE_NAME, _TOKEN)


def test_cookie_matches_rejects_a_non_ascii_token_without_raising() -> None:
    assert not cookie_matches(f'{COOKIE_NAME}="ñ"', COOKIE_NAME, _TOKEN)


def test_request_with_a_non_ascii_cookie_is_rejected() -> None:
    middleware = _middleware()

    async def scenario() -> int:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get(
                "/",
                headers=[(b"cookie", f'{COOKIE_NAME}="ñ"'.encode("latin-1"))],
            )
        return response.status_code

    assert asyncio.run(scenario()) == 403


def test_request_with_a_non_ascii_token_header_is_rejected() -> None:
    middleware = _middleware()

    async def scenario() -> int:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get("/", headers=[(b"x-aivony-token", b"\xf1")])
        return response.status_code

    assert asyncio.run(scenario()) == 403


def test_request_without_the_token_is_rejected() -> None:
    middleware = _middleware()

    async def scenario() -> tuple[int, str]:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get("/")
        return response.status_code, response.text

    status, body = asyncio.run(scenario())

    assert status == 403
    assert "Not authenticated" in body


def test_request_with_the_token_is_allowed() -> None:
    middleware = _middleware()

    async def scenario() -> tuple[int, str]:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get(
                "/",
                headers={"cookie": f"{COOKIE_NAME}={_TOKEN}"},
            )
        return response.status_code, response.text

    status, body = asyncio.run(scenario())

    assert status == 200
    assert body == "ok"


def test_request_with_the_token_header_is_allowed() -> None:
    middleware = _middleware()

    async def scenario() -> int:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get("/", headers={"x-aivony-token": _TOKEN})
        return response.status_code

    assert asyncio.run(scenario()) == 200


def test_request_with_a_bad_host_is_rejected() -> None:
    middleware = _middleware()

    async def scenario() -> int:
        async with _client(middleware, "evil.example") as client:
            response = await client.get(
                "/",
                headers={"cookie": f"{COOKIE_NAME}={_TOKEN}"},
            )
        return response.status_code

    assert asyncio.run(scenario()) == 403


def test_auth_endpoint_exchanges_the_token_for_a_strict_cookie() -> None:
    middleware = _middleware()

    async def scenario() -> tuple[int, str, str]:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get(
                f"/__aivony/auth?token={_TOKEN}",
                follow_redirects=False,
            )
        return (
            response.status_code,
            response.headers.get("set-cookie", ""),
            response.headers.get("referrer-policy", ""),
        )

    status, cookie, referrer = asyncio.run(scenario())

    assert status == 303
    assert f"{COOKIE_NAME}={_TOKEN}" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie or "samesite=strict" in cookie.lower()
    assert referrer == "no-referrer"


def test_auth_endpoint_rejects_a_wrong_token() -> None:
    middleware = _middleware()

    async def scenario() -> int:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get(
                "/__aivony/auth?token=wrong",
                follow_redirects=False,
            )
        return response.status_code

    assert asyncio.run(scenario()) == 403


def test_auth_endpoint_rejects_a_non_ascii_token_without_a_server_error() -> None:
    middleware = _middleware()

    async def scenario() -> int:
        async with _client(middleware, "127.0.0.1") as client:
            response = await client.get(
                "/__aivony/auth?token=%C3%B1",
                follow_redirects=False,
            )
        return response.status_code

    assert asyncio.run(scenario()) == 403


def test_websocket_without_the_cookie_is_closed() -> None:
    sent: list[Message] = []
    called = False

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal called
        called = True

    async def send(message: Message) -> None:
        sent.append(message)

    async def scenario() -> None:
        scope: Scope = {
            "type": "websocket",
            "path": "/",
            "headers": [(b"host", b"127.0.0.1:8080")],
        }
        guarded = LocalOnlyMiddleware(
            inner, token=_TOKEN, allowed_hosts=allowed_hosts("127.0.0.1", 8080)
        )
        await guarded(scope, _receive, send)

    asyncio.run(scenario())

    assert not called
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_non_http_scopes_pass_through() -> None:
    called = False

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal called
        called = True

    async def send(message: Message) -> None:
        del message

    async def scenario() -> None:
        scope: Scope = {"type": "lifespan"}
        guarded = LocalOnlyMiddleware(
            inner, token=_TOKEN, allowed_hosts=allowed_hosts("127.0.0.1", 8080)
        )
        await guarded(scope, _receive, send)

    asyncio.run(scenario())

    assert called
