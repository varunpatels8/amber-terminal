"""textual-serve wrapper that requires Basic auth on every app route."""

from __future__ import annotations

import asyncio

from aiohttp import web
from textual_serve.app_service import AppService
from textual_serve.server import Server, log, to_int

from terminal.auth import basic_auth_middleware


def build_public_url(
    host: str,
    port: int,
    external: str | None = None,
    public: str | None = None,
) -> str:
    """Browser-facing origin. HTTPS here becomes ``wss://`` on the websocket."""
    chosen = (external or public or "").strip().rstrip("/")
    if chosen:
        return chosen
    advertised = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    if port == 443:
        return f"https://{advertised}"
    if port == 80:
        return f"http://{advertised}"
    return f"http://{advertised}:{port}"


def websocket_url(public_url: str) -> str:
    """Match textual-serve: ``https`` origins use ``wss``."""
    base = public_url.rstrip("/")
    http_url = f"{base}/ws"
    if base.startswith("https"):
        return "wss:" + http_url.split(":", 1)[1]
    return "ws:" + http_url.split(":", 1)[1]


class AmberServer(Server):
    """textual-serve with Basic auth in front of the page, static files, and websocket."""

    def __init__(self, *args, password: str | None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.password = password
        self._session_ws: web.WebSocketResponse | None = None
        self._session_done: asyncio.Event | None = None

    async def _make_app(self):
        app = await super()._make_app()
        app.router.add_get("/healthz", self._health)
        if self.password:
            app.middlewares.append(basic_auth_middleware(self.password))
        return app

    async def handle_websocket(self, request: web.Request) -> web.WebSocketResponse:
        """One terminal session at a time (same flow as textual-serve's handler).

        Every websocket spawns its own ``python -m terminal`` (~300 MB with
        OpenBB). Render's free plan has 512 MB, so a reload or a Safari retry
        must replace the old session rather than stack a second process on it.
        """
        websocket = web.WebSocketResponse(heartbeat=15)
        done = asyncio.Event()
        previous, previous_done = self._session_ws, self._session_done
        self._session_ws, self._session_done = websocket, done
        if previous is not None and not previous.closed:
            await previous.close(message=b"replaced by a newer session")
            if previous_done is not None:
                try:
                    await asyncio.wait_for(previous_done.wait(), timeout=15)
                except asyncio.TimeoutError:
                    pass

        width = to_int(request.query.get("width", "80"), 80)
        height = to_int(request.query.get("height", "24"), 24)
        app_service: AppService | None = None
        try:
            await websocket.prepare(request)
            app_service = AppService(
                self.command,
                write_bytes=websocket.send_bytes,
                write_str=websocket.send_str,
                close=websocket.close,
                download_manager=self.download_manager,
                debug=self.debug,
            )
            await app_service.start(width, height)
            try:
                await self._process_messages(websocket, app_service)
            finally:
                await app_service.stop()
        except asyncio.CancelledError:
            await websocket.close()
        except Exception as error:  # noqa: BLE001
            log.exception(error)
        finally:
            if app_service is not None:
                await app_service.stop()
            if self._session_ws is websocket:
                self._session_ws = None
            done.set()
        return websocket

    async def _health(self, _request):
        return web.Response(text="ok\n")
