"""Bloomberg-style command parser.

The primary form is ``TICKER MNEMONIC``, as on a Bloomberg keyboard:
``NVDA GP``, ``NVDA DES``, ``NVDA BT 20 100``. A function-first form
(``GP NVDA``) is accepted as well. Bare words ``N``, ``WEI``, and ``HELP``
need no ticker.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from terminal.constants import FAST_WINDOW, SLOW_WINDOW

_MNEMONICS = {"GP", "HP", "DES", "N", "BT"}
_BARE = {"HELP", "?", "WEI", "N", "Q", "QUIT", "EXIT"}
_TICKER = re.compile(r"^[A-Z0-9\^][A-Z0-9.\^=/\-]{0,31}$")


class ParseError(ValueError):
    """The command line could not be understood."""


@dataclass(frozen=True)
class Command:
    """One parsed command line."""

    mnemonic: str
    ticker: str | None = None
    fast: int = FAST_WINDOW
    slow: int = SLOW_WINDOW


def parse_command(raw: str) -> Command:
    """Parse a command line into a :class:`Command`.

    Raises:
        ParseError: the line is empty, unknown, or has bad arguments.
    """
    text = " ".join(raw.strip().split())
    if not text:
        raise ParseError("Enter a command. Try HELP.")

    parts = text.split(" ")
    upper = [part.upper() for part in parts]

    if len(upper) == 1:
        token = upper[0]
        if token in {"HELP", "?"}:
            return Command("HELP")
        if token == "WEI":
            return Command("WEI")
        if token == "N":
            return Command("N")
        if token in {"Q", "QUIT", "EXIT"}:
            return Command("QUIT")
        raise ParseError(f"Unknown command '{parts[0]}'. Try HELP.")

    mnemonic, ticker, rest = _split_head(parts, upper)
    fast, slow = FAST_WINDOW, SLOW_WINDOW
    if mnemonic == "BT":
        fast, slow = _windows(rest)
    elif rest:
        raise ParseError(
            f"{mnemonic} does not take extra arguments. Try HELP."
        )
    return Command(mnemonic, ticker, fast, slow)


def _split_head(parts: list[str], upper: list[str]) -> tuple[str, str, list[str]]:
    first, second = upper[0], upper[1]
    if second in _MNEMONICS and _is_ticker(first):
        return second, first, upper[2:]
    if first in _MNEMONICS and _is_ticker(second):
        return first, second, upper[2:]
    if first in _BARE and first != "N":
        raise ParseError(f"{first} does not take a ticker. Try HELP.")
    raise ParseError(
        f"Could not read '{parts[0]} {parts[1]}'. "
        "Use TICKER GP, TICKER DES, TICKER N, TICKER BT, WEI, or HELP."
    )


def _is_ticker(token: str) -> bool:
    return _TICKER.fullmatch(token) is not None and token not in _MNEMONICS | _BARE


def _windows(rest: list[str]) -> tuple[int, int]:
    if not rest:
        return FAST_WINDOW, SLOW_WINDOW
    if len(rest) != 2 or not all(piece.isdigit() for piece in rest):
        raise ParseError("Custom backtest windows look like: NVDA BT 20 100")
    fast, slow = int(rest[0]), int(rest[1])
    if fast < 2 or slow <= fast or slow > 400:
        raise ParseError("SMA windows must satisfy 2 <= fast < slow <= 400.")
    return fast, slow
