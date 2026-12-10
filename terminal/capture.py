"""Export real Textual screenshots of the running terminal.

    python -m terminal.capture

The app loads live quotes, then drives ``NVDA GP``, ``NVDA BT``, and
``NVDA DES``. SVG files are Textual's own screenshot export; PNG copies
are written beside them when a converter is available.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "screenshots"


async def _wait(pilot, name: str, previous: int, seconds: int) -> None:
    steps = seconds * 2
    for _ in range(steps):
        if pilot.app.ready.get(name, 0) > previous:
            if pilot.app.state.get(name) == "error":
                raise SystemExit(f"{name} failed: {pilot.app.errors.get(name)}")
            return
        await pilot.pause(0.5)
    raise SystemExit(
        f"Timed out waiting for {name}. "
        f"state={pilot.app.state.get(name)!r} error={pilot.app.errors.get(name)!r}"
    )


async def _type(pilot, line: str) -> None:
    pilot.app.query_one("#command").focus()
    keys = ["space" if char == " " else char for char in line]
    await pilot.press(*keys, "enter")


def _save(app, name: str) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    app.save_screenshot(name, path=str(SHOTS))
    path = SHOTS / name
    print(path)
    return path


async def drive(pilot) -> None:
    app = pilot.app
    await _wait(pilot, "world", 0, 90)
    await _wait(pilot, "news", 0, 90)
    await pilot.pause(0.8)
    _save(app, "world-markets.svg")

    before = app.ready.get("chart", 0)
    await _type(pilot, "nvda gp")
    await _wait(pilot, "chart", before, 120)
    await pilot.pause(1.2)
    _save(app, "nvda-gp.svg")

    before = app.ready.get("backtest", 0)
    await _type(pilot, "nvda bt")
    await _wait(pilot, "backtest", before, 180)
    await pilot.pause(0.8)
    _save(app, "nvda-bt.svg")

    before = app.ready.get("chart", 0)
    await _type(pilot, "nvda des")
    await _wait(pilot, "chart", before, 120)
    await pilot.pause(0.6)
    _save(app, "nvda-des.svg")
    app.exit()


def _png(svg: Path) -> None:
    png = svg.with_suffix(".png")
    try:
        import cairosvg
    except ImportError:
        print(f"cairosvg not installed; left {svg.name} as SVG", file=sys.stderr)
        return
    cairosvg.svg2png(url=str(svg), write_to=str(png), scale=2)
    print(png)


def _assert_phone(app) -> None:
    classes = set(app.screen.classes)
    if "-phone" not in classes:
        raise SystemExit(f"expected -phone layout, screen classes={classes}")
    if app.query_one("#shortcuts").display is False:
        raise SystemExit("shortcut bar is hidden on the phone layout")


async def drive_mobile(pilot) -> None:
    """One panel at a time, the width of an iPhone through textual-serve."""
    app = pilot.app
    await _wait(pilot, "world", 0, 90)
    await pilot.pause(0.6)
    _assert_phone(app)
    if not app.query_one("#world").display or app.query_one("#chart").display:
        raise SystemExit("phone layout did not show only the world panel")
    _save(app, "mobile-world.svg")

    before = app.ready.get("chart", 0)
    await pilot.click("#go-gp")
    await _wait(pilot, "chart", before, 120)
    await pilot.pause(1.0)
    if not app.query_one("#chart").display or app.query_one("#world").display:
        raise SystemExit("GP did not switch to the chart panel")
    _save(app, "mobile-nvda-gp.svg")

    before = app.ready.get("backtest", 0)
    await pilot.click("#go-bt")
    await _wait(pilot, "backtest", before, 180)
    await pilot.pause(0.8)
    if not app.query_one("#backtest").display or app.query_one("#chart").display:
        raise SystemExit("BT did not switch to the backtest panel")
    _save(app, "mobile-nvda-bt.svg")
    app.exit()


def main() -> None:
    from terminal.app import TerminalApp
    from terminal.data.market import warm

    warm()
    mobile = "--mobile" in sys.argv
    app = TerminalApp()
    if mobile:
        # ~390 CSS pixels at textual-serve's 16px cell is about 41 columns.
        app.run(headless=True, size=(41, 38), auto_pilot=drive_mobile)
        for name in ("mobile-world.svg", "mobile-nvda-gp.svg", "mobile-nvda-bt.svg"):
            _png(SHOTS / name)
        return
    app.run(headless=True, size=(156, 48), auto_pilot=drive)
    for name in ("world-markets.svg", "nvda-gp.svg", "nvda-bt.svg", "nvda-des.svg"):
        _png(SHOTS / name)


if __name__ == "__main__":
    main()
