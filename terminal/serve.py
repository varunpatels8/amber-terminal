"""Public web entrypoint used by Docker and Render.

Binds ``0.0.0.0:$PORT``. Websocket URLs are built from ``RENDER_EXTERNAL_URL``
(or ``PUBLIC_URL``) so a TLS proxy serves ``wss://`` rather than ``ws://0.0.0.0``.
"""

from __future__ import annotations

import os
import sys

from terminal.auth import PublicAuthRequired, gate_password, password_from_env
from terminal.web import AmberServer, build_public_url


def main() -> int:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    try:
        password = gate_password(host, password_from_env())
    except PublicAuthRequired as exc:
        print(exc, file=sys.stderr)
        return 1
    public = build_public_url(
        host,
        port,
        os.environ.get("RENDER_EXTERNAL_URL"),
        os.environ.get("PUBLIC_URL"),
    )
    print(f"AMBER web {public} (bind {host}:{port})", flush=True)
    AmberServer(
        "python -m terminal",
        host=host,
        port=port,
        title="AMBER",
        public_url=public,
        password=password,
    ).serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
