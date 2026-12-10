"""Local-only guard for the browser server.

The UI binds to loopback by default and mints a random per-session token. The
printed URL carries the token once; the auth endpoint exchanges it for an
HttpOnly, SameSite=Strict cookie. Every later HTTP request and WebSocket
handshake must present that cookie (or the same token in the
``X-Aivony-Token`` header) and a ``Host`` header on the allowlist, which blocks
a malicious page from driving the local server and DNS-rebinding-style
requests. This module uses only the standard library so its tests run without
the optional ``ui`` extra.
"""

from __future__ import annotations

import secrets
import socket
from collections.abc import Awaitable, Callable, MutableMapping
from http.cookies import CookieError, SimpleCookie
from typing import Any, cast
from urllib.parse import parse_qs, quote

AUTH_PATH = "/__aivony/auth"
COOKIE_NAME = "aivony_ui_token"
_COOKIE_MAX_AGE_SECONDS = 12 * 60 * 60
_LOOPBACK_BINDS = frozenset({"127.0.0.1", "localhost", "::1"})
_PUBLIC_BINDS = frozenset({"0.0.0.0", "::", ""})

Message = MutableMapping[str, Any]
Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def choose_port(host: str, port: int) -> int:
    """Return ``port``, or a free port bound on ``host`` when it is zero.

    The probe socket is closed before NiceGUI binds, so there is a tiny window
    where another process could take the port; the alternative is starting the
    server on port zero and reading the kernel-assigned port back from uvicorn,
    which NiceGUI does not expose before printing the URL. The window is
    acceptable for a local single-user app and the bind failure is reported.
    """
    if port != 0:
        return port
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return int(probe.getsockname()[1])


def allowed_hosts(host: str, port: int) -> frozenset[str]:
    """Build the ``Host`` header allowlist for the chosen bind and port."""
    names = {host.lower(), "127.0.0.1", "localhost", "::1"}
    if not is_loopback_bind(host):
        # An explicit public bind is an opt-in escape hatch. Accept the local
        # addresses too so the machine can be reached by its own name/IP, while
        # still rejecting an attacker-controlled Host (DNS rebinding).
        names.update(_local_addresses())
    hosts: set[str] = set()
    for name in names:
        if not name:
            continue
        bracketed = f"[{name}]" if ":" in name and not name.startswith("[") else name
        hosts.add(f"{bracketed}:{port}")
    return frozenset(hosts)


def _local_addresses() -> set[str]:
    """Return the addresses this machine's hostname resolves to, best effort."""
    try:
        info = socket.getaddrinfo(socket.gethostname(), None)
    except OSError:
        return set()
    addresses: set[str] = set()
    for entry in info:
        address = entry[4][0]
        if isinstance(address, str):
            addresses.add(address)
    return addresses


def auth_url(host: str, port: int, token: str) -> str:
    """Return the one-time tokenized URL printed for the user."""
    display = "127.0.0.1" if host in _PUBLIC_BINDS else host
    if display == "::":
        display = "::1"
    if ":" in display and not display.startswith("["):
        display = f"[{display}]"
    return f"http://{display}:{port}{auth_path(token)}"


def auth_path(token: str) -> str:
    """Return the tokenized auth path, also used for NiceGUI's browser launch."""
    return f"{AUTH_PATH}?token={quote(token, safe='')}"


def is_loopback_bind(host: str) -> bool:
    """Whether the bind address keeps the server on this machine."""
    return host in _LOOPBACK_BINDS


def cookie_matches(cookie_header: str | None, name: str, expected: str) -> bool:
    """Constant-time check for the session cookie in a raw Cookie header."""
    if not cookie_header:
        return False
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(cookie_header)
    except CookieError:
        return False
    morsel = jar.get(name)
    return morsel is not None and _secret_matches(morsel.value, expected)


class LocalOnlyMiddleware:
    """ASGI guard for HTTP requests and WebSocket handshakes."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str,
        allowed_hosts: frozenset[str],
        auth_path: str = AUTH_PATH,
        cookie_name: str = COOKIE_NAME,
    ) -> None:
        self.app: ASGIApp = app
        self.token: str = token
        self.allowed_hosts: frozenset[str] = allowed_hosts
        self.auth_path: str = auth_path
        self.cookie_name: str = cookie_name

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the Host header and session cookie before delegating."""
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        host = _header(scope, "host").lower()
        path = str(scope.get("path", ""))
        if scope["type"] == "http" and path == self.auth_path:
            await self._handle_auth(scope, receive, send, host)
            return

        if host not in self.allowed_hosts:
            await self._reject(
                scope,
                send,
                "Host not allowed. Open the URL printed by 'aivony ui'.",
            )
            return
        if not self._authorized(scope):
            await self._reject(
                scope,
                send,
                "Not authenticated. Open the URL printed by 'aivony ui'.",
            )
            return
        await self.app(scope, receive, send)

    def _authorized(self, scope: Scope) -> bool:
        """Accept the HttpOnly cookie or an explicit per-session token header."""
        if cookie_matches(_header(scope, "cookie"), self.cookie_name, self.token):
            return True
        header_token = _header(scope, "x-aivony-token")
        return bool(header_token) and _secret_matches(header_token, self.token)

    async def _handle_auth(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        host: str,
    ) -> None:
        """Validate the one-time token and set the session cookie."""
        if scope.get("method") != "GET":
            await self._send_http(send, 405, "Method not allowed.")
            return
        if host not in self.allowed_hosts:
            await self._send_http(send, 403, "Host not allowed.")
            return
        raw_query = scope.get("query_string", b"")
        query = parse_qs(raw_query.decode("latin-1"), keep_blank_values=True)
        provided = query.get("token", [""])[0]
        if not provided or not _secret_matches(provided, self.token):
            await self._send_http(
                send,
                403,
                "Invalid session token. Open the URL printed by 'aivony ui'.",
            )
            return
        cookie = _session_cookie(self.cookie_name, self.token)
        headers = [
            (b"location", b"/"),
            (b"set-cookie", cookie.encode("latin-1")),
            (b"cache-control", b"no-store"),
            (b"referrer-policy", b"no-referrer"),
            (b"x-content-type-options", b"nosniff"),
        ]
        await send({"type": "http.response.start", "status": 303, "headers": headers})
        await send({"type": "http.response.body", "body": b""})

    async def _reject(self, scope: Scope, send: Send, message: str) -> None:
        """Reject an HTTP request with 403 or close a WebSocket handshake."""
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await self._send_http(send, 403, message)

    @staticmethod
    async def _send_http(send: Send, status: int, message: str) -> None:
        """Send a plain-text response without caching it."""
        body = message.encode("utf-8")
        headers = [
            (b"content-type", b"text/plain; charset=utf-8"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def _secret_matches(provided: str, expected: str) -> bool:
    """Compare a candidate token as bytes, so non-ASCII input is a mismatch.

    ``secrets.compare_digest`` raises TypeError when two ``str`` values are not
    ASCII-only; a request with a non-ASCII token must be rejected with 403, not
    crash the server with a 500.
    """
    return secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _session_cookie(name: str, token: str) -> str:
    """Serialize the HttpOnly SameSite=Strict session cookie."""
    jar: SimpleCookie = SimpleCookie()
    jar[name] = token
    morsel = jar[name]
    morsel["httponly"] = True
    morsel["samesite"] = "Strict"
    morsel["path"] = "/"
    morsel["max-age"] = str(_COOKIE_MAX_AGE_SECONDS)
    return morsel.OutputString()


def _header(scope: Scope, name: str) -> str:
    """Read one request header from an ASGI scope; the last value wins."""
    target = name.lower().encode("latin-1")
    value = ""
    raw_headers = cast(list[tuple[bytes, bytes]], scope.get("headers", []))
    for raw_name, raw_value in raw_headers:
        if raw_name.lower() == target:
            value = raw_value.decode("latin-1")
    return value


__all__ = [
    "AUTH_PATH",
    "COOKIE_NAME",
    "LocalOnlyMiddleware",
    "allowed_hosts",
    "auth_path",
    "auth_url",
    "choose_port",
    "cookie_matches",
    "is_loopback_bind",
]
