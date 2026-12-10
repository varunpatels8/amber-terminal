"""HTTP Basic auth for the public web terminal.

Safari on iPhone prompts for a username and password when it sees
``WWW-Authenticate: Basic``. The username is ignored. The password is
``AMBER_PASSWORD``. The same check runs for the HTML page and for the
websocket upgrade, so an unauthenticated browser cannot open a session.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os

from aiohttp import web

REALM = "AMBER"
HEALTH_PATH = "/healthz"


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


def basic_auth_middleware(password: str):
    """aiohttp middleware. ``/healthz`` stays open so a platform probe can succeed."""

    @web.middleware
    async def middleware(request: web.Request, handler):
        if request.path == HEALTH_PATH:
            return await handler(request)
        header = request.headers.get("Authorization")
        if not authorized(header, password):
            return web.Response(
                status=401,
                text="Authentication required\n",
                headers={"WWW-Authenticate": f'Basic realm="{REALM}", charset="UTF-8"'},
            )
        return await handler(request)

    return middleware
