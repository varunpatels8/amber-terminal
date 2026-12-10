"""textual-serve wrapper that requires Basic auth on every app route."""

from __future__ import annotations

from textual_serve.server import Server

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

    async def _make_app(self):
        app = await super()._make_app()
        app.router.add_get("/healthz", self._health)
        if self.password:
            app.middlewares.append(basic_auth_middleware(self.password))
        return app

    async def _health(self, _request):
        from aiohttp import web

        return web.Response(text="ok\n")
