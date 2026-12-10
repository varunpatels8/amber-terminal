"""HTTP Basic auth for the public web terminal.

Safari on iPhone prompts for a username and password when it sees
``WWW-Authenticate: Basic``. The username is ignored. The password is
``AMBER_PASSWORD``. The same check runs for the HTML page and for the
websocket upgrade, so an unauthenticated browser cannot open a session.
Because Safari omits Basic credentials on the websocket upgrade, a signed
session cookie set after a good Basic login is also accepted on every path.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os
import time

from aiohttp import web

REALM = "AMBER"
HEALTH_PATH = "/healthz"
COOKIE_NAME = "amber_session"
SESSION_SECONDS = 30 * 24 * 3600


class PublicAuthRequired(RuntimeError):
    """Raised when a public bind is attempted without AMBER_PASSWORD."""


def host_is_public(host: str) -> bool:
    """True when the process is reachable beyond the local machine."""
    return host.strip().lower() not in {"127.0.0.1", "localhost", "::1"}


def password_from_env(environ: dict[str, str] | None = None) -> str:
    source = os.environ if environ is None else environ
    return source.get("AMBER_PASSWORD", "").strip()


def gate_password(host: str, password: str | None) -> str | None:
    """Return the password to enforce, or None for a local open server.

    A public bind (``0.0.0.0``, a LAN address, Render) with an empty
    password raises :class:`PublicAuthRequired` instead of serving open.
    """
    cleaned = (password or "").strip()
    if host_is_public(host) and not cleaned:
        raise PublicAuthRequired(
            "AMBER_PASSWORD is not set. Refusing to serve on a public address."
        )
    return cleaned or None


def authorized(authorization: str | None, password: str) -> bool:
    """True when ``authorization`` is Basic auth with the expected password."""
    if not authorization:
        return False
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "basic" or not token.strip():
        return False
    try:
        decoded = base64.b64decode(token.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    _username, separator, supplied = decoded.partition(":")
    if not separator:
        return False
    return _constant_equal(supplied, password)


def _constant_equal(supplied: str, expected: str) -> bool:
    supplied_b = supplied.encode("utf-8")
    expected_b = expected.encode("utf-8")
    if len(supplied_b) != len(expected_b):
        hmac.compare_digest(expected_b, expected_b)
        return False
    return hmac.compare_digest(supplied_b, expected_b)


def make_session_token(password: str, now: float | None = None) -> str:
    """``<expiry>.<hmac>``: an HMAC-SHA256 of the expiry, keyed with the password."""
    expires = int((time.time() if now is None else now) + SESSION_SECONDS)
    return f"{expires}.{_sign(password, expires)}"


def _sign(password: str, expires: int) -> str:
    return hmac.new(
        password.encode("utf-8"), f"amber-session-v1:{expires}".encode(), "sha256"
    ).hexdigest()


def valid_session_token(token: str | None, password: str, now: float | None = None) -> bool:
    if not token:
        return False
    expiry, _, signature = token.partition(".")
    try:
        expires = int(expiry)
    except ValueError:
        return False
    if expires < (time.time() if now is None else now):
        return False
    return hmac.compare_digest(
        signature.encode("utf-8"), _sign(password, expires).encode("utf-8")
    )


def _is_https(request: web.Request) -> bool:
    return request.secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"


def basic_auth_middleware(password: str):
    """aiohttp middleware. ``/healthz`` stays open so a platform probe can succeed.

    Safari does not send Basic credentials on the websocket upgrade, so a
    successful Basic login on a normal page also sets a signed session cookie.
    The cookie or Basic auth is accepted on every path, including ``/ws``.
    """

    @web.middleware
    async def middleware(request: web.Request, handler):
        if request.path == HEALTH_PATH:
            return await handler(request)
        if valid_session_token(request.cookies.get(COOKIE_NAME), password):
            return await handler(request)
        if authorized(request.headers.get("Authorization"), password):
            response = await handler(request)
            if not isinstance(response, web.WebSocketResponse) and not response.prepared:
                response.set_cookie(
                    COOKIE_NAME,
                    make_session_token(password),
                    max_age=SESSION_SECONDS,
                    httponly=True,
                    secure=_is_https(request),
                    samesite="Lax",
                    path="/",
                )
            return response
        return web.Response(
            status=401,
            text="Authentication required\n",
            headers={"WWW-Authenticate": f'Basic realm="{REALM}", charset="UTF-8"'},
        )

    return middleware
