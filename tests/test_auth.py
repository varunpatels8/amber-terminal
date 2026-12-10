"""Basic auth must cover the page and the websocket, and a public bind needs a password."""

import asyncio

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from terminal.auth import (
    PublicAuthRequired,
    authorized,
    basic_auth_middleware,
    make_session_token,
    gate_password,
    host_is_public,
)
from terminal.web import build_public_url, websocket_url


def _basic(user: str, password: str) -> str:
    return aiohttp.encode_basic_auth(user, password)


def test_authorized_accepts_the_password_and_rejects_the_rest():
    assert authorized(_basic("amber", "correct horse"), "correct horse")
    assert authorized(_basic("anyone", "correct horse"), "correct horse")
    assert not authorized(_basic("amber", "wrong"), "correct horse")
    assert not authorized(_basic("amber", "correct horse"), "correct horse!")
    assert not authorized(None, "correct horse")
    assert not authorized("Bearer token", "correct horse")
    assert not authorized("Basic !!!", "correct horse")
    assert not authorized("Basic", "correct horse")


def test_password_with_a_colon_is_compared_in_full():
    header = _basic("amber", "a:b:c")
    assert authorized(header, "a:b:c")
    assert not authorized(header, "a:b")


def test_public_bind_without_a_password_is_refused():
    assert host_is_public("0.0.0.0")
    assert host_is_public("::")
    assert not host_is_public("127.0.0.1")
    assert not host_is_public("localhost")
    with pytest.raises(PublicAuthRequired):
        gate_password("0.0.0.0", None)
    with pytest.raises(PublicAuthRequired):
        gate_password("0.0.0.0", "   ")
    assert gate_password("127.0.0.1", None) is None
    assert gate_password("127.0.0.1", "secret") == "secret"
    assert gate_password("0.0.0.0", "secret") == "secret"


def test_render_external_url_becomes_a_wss_websocket():
    origin = build_public_url(
        "0.0.0.0",
        10000,
        external="https://amber.example.onrender.com/",
    )
    assert origin == "https://amber.example.onrender.com"
    assert websocket_url(origin) == "wss://amber.example.onrender.com/ws"
    local = build_public_url("0.0.0.0", 8000)
    assert local == "http://127.0.0.1:8000"
    assert websocket_url(local) == "ws://127.0.0.1:8000/ws"


def test_middleware_blocks_the_page_and_the_websocket():
    asyncio.run(_exercise_middleware())


async def _exercise_middleware() -> None:
    app = web.Application(middlewares=[basic_auth_middleware("s3cret")])

    async def index(_request):
        return web.Response(text="terminal\n")

    async def health(_request):
        return web.Response(text="ok\n")

    async def ws(request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        await socket.close()
        return socket

    app.router.add_get("/", index)
    app.router.add_get("/healthz", health)
    app.router.add_get("/ws", ws)

    async with TestClient(TestServer(app)) as client:
        anon = await client.get("/")
        assert anon.status == 401
        assert anon.headers["WWW-Authenticate"].startswith("Basic ")

        bad = await client.get("/", headers={"Authorization": _basic("amber", "nope")})
        assert bad.status == 401

        with pytest.raises(aiohttp.WSServerHandshakeError) as early:
            await client.ws_connect("/ws")
        assert early.value.status == 401

        good = await client.get("/", headers={"Authorization": _basic("safari", "s3cret")})
        assert good.status == 200
        assert await good.text() == "terminal\n"
        assert "amber_session" in good.cookies

        probe = await client.get("/healthz")
        assert probe.status == 200

        # The client's cookie jar now holds the session cookie: no Basic header needed,
        # which is exactly what Safari does on the websocket upgrade.
        socket = await client.ws_connect("/ws")
        await socket.close()

    async with TestClient(TestServer(app), cookie_jar=aiohttp.DummyCookieJar()) as bare:
        with pytest.raises(aiohttp.WSServerHandshakeError) as wrong:
            await bare.ws_connect("/ws", headers={"Authorization": _basic("amber", "nope")})
        assert wrong.value.status == 401
        with pytest.raises(aiohttp.WSServerHandshakeError) as forged:
            await bare.ws_connect("/ws", headers={"Cookie": "amber_session=9999999999.deadbeef"})
        assert forged.value.status == 401
        expired = make_session_token("s3cret", now=0)
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await bare.ws_connect("/ws", headers={"Cookie": f"amber_session={expired}"})
        other = make_session_token("different")
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await bare.ws_connect("/ws", headers={"Cookie": f"amber_session={other}"})

        socket = await bare.ws_connect("/ws", headers={"Authorization": _basic("amber", "s3cret")})
        await socket.close()
        cookie = make_session_token("s3cret")
        socket = await bare.ws_connect("/ws", headers={"Cookie": f"amber_session={cookie}"})
        await socket.close()
