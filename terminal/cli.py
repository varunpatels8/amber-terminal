"""``textual serve`` for this terminal.

Textual 8 keeps browser serving in the ``textual-serve`` package and no
longer installs a ``textual`` console script. This module is that command:

    textual serve "python -m terminal"
"""

from __future__ import annotations

import sys

from terminal.auth import PublicAuthRequired, gate_password, password_from_env
from terminal.web import AmberServer, build_public_url

USAGE = """\
usage: textual serve [--host HOST] [--port PORT] [COMMAND]

  textual serve "python -m terminal"
  textual serve --host 0.0.0.0 --port 8000 "python -m terminal"

Open the printed URL in a browser. Use --host 0.0.0.0 to reach it from an
iPhone on the same network.
"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help", "help"}:
        print(USAGE)
        return 0 if args else 2
    if args[0] != "serve":
        print(USAGE, file=sys.stderr)
        return 2
    rest = args[1:]
    if any(item in {"-h", "--help", "help"} for item in rest):
        print(USAGE)
        return 0
    host, port, command = _parse(rest)
    try:
        password = gate_password(host, password_from_env())
    except PublicAuthRequired as exc:
        print(exc, file=sys.stderr)
        return 1
    public = build_public_url(host, port)
    AmberServer(
        command,
        host=host,
        port=port,
        title="AMBER",
        public_url=public,
        password=password,
    ).serve()
    return 0


def _parse(args: list[str]) -> tuple[str, int, str]:
    host = "127.0.0.1"
    port = 8000
    command: list[str] = []
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--host" and index + 1 < len(args):
            host = args[index + 1]
            index += 2
            continue
        if item == "--port" and index + 1 < len(args):
            port = int(args[index + 1])
            index += 2
            continue
        if item.startswith("--host="):
            host = item.split("=", 1)[1]
            index += 1
            continue
        if item.startswith("--port="):
            port = int(item.split("=", 1)[1])
            index += 1
            continue
        command.append(item)
        index += 1
    line = " ".join(command).strip() or "python -m terminal"
    return host, port, line


if __name__ == "__main__":
    raise SystemExit(main())
