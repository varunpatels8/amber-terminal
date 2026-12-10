"""AMBER application shell."""

from __future__ import annotations

import os
from datetime import datetime, timezone

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Vertical
from textual.message import Message
from textual.theme import Theme
from textual.widgets import Button, Input, Static
from textual.worker import get_current_worker

from terminal.backtest.engine import run_backtest
from terminal.commands import ParseError, parse_command
from terminal.constants import BACKTEST_YEARS, CHART_YEARS, FAST_WINDOW, SLOW_WINDOW
from terminal.data.market import (
    clean_error,
    get_history,
    load_description,
    load_news,
    load_world,
)
from terminal.panels import (
    BacktestPanel,
    ChartPanel,
    CommandBar,
    CommandInput,
    NewsPanel,
    ShortcutBar,
    WorldPanel,
)
from terminal.render import render_description, render_help, render_news

AMBER_THEME = Theme(
    name="amber",
    primary="#ffb000",
    secondary="#aa7700",
    warning="#ffb000",
    error="#ff5252",
    success="#00e676",
    accent="#ffb000",
    foreground="#ffb000",
    background="#000000",
    surface="#000000",
    panel="#000000",
    boost="#1a1200",
    dark=True,
)


INITIAL_LOAD_DELAY = float(os.environ.get("AMBER_LOAD_DELAY", "1.5"))


class _Ready(Message):
    def __init__(self, name: str, payload) -> None:
        super().__init__()
        self.name = name
        self.payload = payload


class _Failed(Message):
    def __init__(self, name: str, message: str) -> None:
        super().__init__()
        self.name = name
        self.message = message


class TerminalApp(App):
    """Black screen, amber text, command line on top."""

    TITLE = "AMBER"
    # Under 80 columns (an iPhone through textual-serve is about 40) the
    # screen gets "-phone" and panels stack. Wider terminals stay "-desk".
    HORIZONTAL_BREAKPOINTS = [(0, "-phone"), (80, "-desk")]
    CSS = """
    Screen {
        background: #000000;
        color: #ffb000;
    }
    #topbar {
        dock: top;
        height: 3;
        background: #000000;
    }
    Screen.-phone #topbar {
        height: 6;
    }
    #cmdbar {
        height: 3;
        background: #000000;
        border: solid #ffb000;
        padding: 0 1;
    }
    #prompt {
        width: 10;
        height: 1;
        color: #ffb000;
        text-style: bold;
        content-align: left middle;
    }
    #command {
        width: 1fr;
        height: 1;
        border: none;
        background: #000000;
        color: #ffb000;
        padding: 0;
    }
    #command:focus {
        border: none;
    }
    #shortcuts {
        display: none;
        height: 0;
        background: #000000;
    }
    Screen.-phone #shortcuts {
        display: block;
        height: 3;
    }
    Button.shortcut {
        width: 1fr;
        height: 3;
        min-width: 4;
        margin: 0;
        padding: 0;
        background: #000000;
        color: #ffb000;
        border: solid #aa7700;
        text-style: bold;
    }
    Button.shortcut.-active {
        background: #ffb000;
        color: #000000;
    }
    #workspace {
        layout: grid;
        grid-size: 2 2;
        grid-columns: 46 1fr;
        grid-rows: 1fr 1fr;
        height: 1fr;
    }
    Screen.-phone #workspace {
        layout: vertical;
        height: 1fr;
    }
    Screen.-phone .panel {
        display: none;
        height: 1fr;
        width: 1fr;
    }
    Screen.-phone .panel.-active {
        display: block;
    }
    .panel {
        border: solid #ffb000;
        background: #000000;
        color: #ffb000;
        padding: 0 1;
        height: 100%;
    }
    .panel.failed {
        border: solid #ff5252;
    }
    #world-table {
        height: 1fr;
        background: #000000;
        color: #ffb000;
    }
    #world-foot {
        height: 1;
        color: #aa7700;
    }
    #chart-meta {
        height: 1;
        color: #ffb000;
    }
    #chart-plot {
        height: 1fr;
    }
    #chart-scroll {
        height: 1fr;
    }
    #chart-body, #news-body, #bt-body {
        height: auto;
        color: #ffb000;
    }
    #status {
        dock: bottom;
        height: 1;
        background: #120e00;
        color: #ffb000;
        padding: 0 1;
    }
    DataTable > .datatable--header {
        background: #000000;
        color: #ffb000;
        text-style: bold;
    }
    DataTable > .datatable--even-row {
        background: #000000;
    }
    """
    BINDINGS = [
        Binding("f1", "help", "Help"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._status = "Ready"
        self._status_error = False
        self._last_ticker = "NVDA"
        self._phone_mode = "world"
        self.state: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        self.ready: dict[str, int] = {
            "world": 0,
            "chart": 0,
            "news": 0,
            "backtest": 0,
        }

    def compose(self) -> ComposeResult:
        with Vertical(id="topbar"):
            yield CommandBar(id="cmdbar")
            yield ShortcutBar(id="shortcuts")
        with Grid(id="workspace"):
            yield WorldPanel(id="world", classes="panel -active")
            yield ChartPanel(id="chart", classes="panel")
            yield NewsPanel(id="news", classes="panel")
            yield BacktestPanel(id="backtest", classes="panel")
        yield Static("", id="status")

    def on_mount(self) -> None:
        self.register_theme(AMBER_THEME)
        self.theme = "amber"
        self.query_one(CommandInput).focus()
        for panel, title in (
            ("#world", "WORLD MARKETS"),
            ("#chart", "CHART"),
            ("#news", "NEWS"),
            ("#backtest", "BACKTEST"),
        ):
            self.query_one(panel).border_title = title
        self.show_panel("world")
        self._paint_status()
        self.set_interval(1, self._paint_status)
        self.set_interval(60, self._quiet_refresh)
        # Let the first frame reach the browser before the heavy OpenBB import starts.
        self.set_timer(INITIAL_LOAD_DELAY, self._initial_load)

    def _initial_load(self) -> None:
        self.load_world()
        self.load_news(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        if isinstance(event.input, CommandInput):
            event.input.remember(text)
        self._run(text)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        mnemonic = {
            "go-wei": "WEI",
            "go-gp": "GP",
            "go-n": "N",
            "go-bt": "BT",
            "go-des": "DES",
        }.get(button_id)
        if mnemonic is None:
            return
        self._run(self._shortcut_line(mnemonic))

    def action_help(self) -> None:
        self.query_one(ChartPanel).show_text("HELP", render_help())
        self._set_status("HELP")

    def _run(self, text: str) -> None:
        try:
            command = parse_command(text)
        except ParseError as exc:
            self._set_status(str(exc), error=True)
            return
        if command.mnemonic == "HELP":
            self.show_panel("chart")
            self.action_help()
            return
        if command.ticker:
            self._last_ticker = command.ticker
        if command.mnemonic == "QUIT":
            self.exit()
            return
        if command.mnemonic == "WEI":
            self.show_panel("world")
            self._set_status("Refreshing world markets…")
            self.load_world(force=True)
            return
        if command.mnemonic in {"GP", "HP"}:
            assert command.ticker
            self.show_panel("chart")
            self._set_status(f"Loading {command.ticker} GP…")
            self.query_one(ChartPanel).border_title = f"GP  {command.ticker}  …"
            self.load_chart(command.ticker)
            return
        if command.mnemonic == "DES":
            assert command.ticker
            self.show_panel("des")
            self._set_status(f"Loading {command.ticker} DES…")
            self.query_one(ChartPanel).border_title = f"DES  {command.ticker}  …"
            self.load_description(command.ticker)
            return
        if command.mnemonic == "N":
            self.show_panel("news")
            label = command.ticker or "market"
            self._set_status(f"Loading news {label}…")
            self.load_news(command.ticker)
            return
        if command.mnemonic == "BT":
            assert command.ticker
            self.show_panel("backtest")
            self._set_status(f"Backtesting {command.ticker} {command.fast}/{command.slow}…")
            self.query_one(BacktestPanel).show_loading(
                command.ticker, command.fast, command.slow
            )
            self.load_backtest(command.ticker, command.fast, command.slow)

    def show_panel(self, mode: str) -> None:
        """On a phone, show one panel. On a wide terminal every panel stays visible."""
        self._phone_mode = mode
        panel_id = {
            "world": "world",
            "chart": "chart",
            "des": "chart",
            "news": "news",
            "backtest": "backtest",
        }[mode]
        for key in ("world", "chart", "news", "backtest"):
            self.query_one(f"#{key}").set_class(key == panel_id, "-active")
        for key, button_id in (
            ("world", "go-wei"),
            ("chart", "go-gp"),
            ("news", "go-n"),
            ("backtest", "go-bt"),
            ("des", "go-des"),
        ):
            self.query_one(f"#{button_id}", Button).set_class(key == mode, "-active")
        if panel_id == "chart":
            chart = self.query_one(ChartPanel)
            if chart._frame is not None:
                chart.call_after_refresh(chart._draw)
        if panel_id == "backtest":
            backtest = self.query_one(BacktestPanel)
            if backtest._result is not None:
                backtest._paint()

    def _shortcut_line(self, mnemonic: str) -> str:
        raw = self.query_one(CommandInput).value.strip()
        if mnemonic == "WEI":
            return "WEI"
        if mnemonic == "N" and not raw:
            return "N"
        if raw:
            try:
                parsed = parse_command(raw)
            except ParseError:
                parsed = None
            if parsed is not None and parsed.mnemonic == mnemonic:
                return raw
            ticker = raw.split()[0]
        else:
            ticker = self._last_ticker
        if mnemonic == "BT":
            return f"{ticker} BT {FAST_WINDOW} {SLOW_WINDOW}"
        return f"{ticker} {mnemonic}"

    def _quiet_refresh(self) -> None:
        self.load_world()

    def load_world(self, force: bool = False) -> None:
        self._mark("world", "loading")
        self._world_worker(force)

    def load_news(self, symbol: str | None) -> None:
        self._mark("news", "loading")
        self._news_worker(symbol)

    def load_chart(self, symbol: str) -> None:
        self._mark("chart", "loading")
        self._chart_worker(symbol)

    def load_description(self, symbol: str) -> None:
        self._mark("chart", "loading")
        self._des_worker(symbol)

    def load_backtest(self, symbol: str, fast: int, slow: int) -> None:
        self._mark("backtest", "loading")
        self._backtest_worker(symbol, fast, slow)

    @staticmethod
    def _alive() -> bool:
        return not get_current_worker().is_cancelled

    def _work(self, name: str, fn) -> None:
        try:
            payload = fn()
        except Exception as exc:  # noqa: BLE001 - the panel shows the message
            if self._alive():
                self.post_message(_Failed(name, clean_error(exc)))
            return
        if self._alive():
            self.post_message(_Ready(name, payload))

    def _world_worker(self, force: bool):
        self.run_worker(
            lambda: self._work("world", lambda: load_world(force=force)),
            thread=True,
            exclusive=True,
            group="world",
            exit_on_error=False,
        )

    def _news_worker(self, symbol: str | None):
        self.run_worker(
            lambda: self._work("news", lambda: load_news(symbol)),
            thread=True,
            exclusive=True,
            group="news",
            exit_on_error=False,
        )

    def _chart_worker(self, symbol: str):
        self.run_worker(
            lambda: self._work("chart", lambda: (symbol, get_history(symbol, CHART_YEARS))),
            thread=True,
            exclusive=True,
            group="chart",
            exit_on_error=False,
        )

    def _des_worker(self, symbol: str):
        self.run_worker(
            lambda: self._work("des", lambda: load_description(symbol)),
            thread=True,
            exclusive=True,
            group="chart",
            exit_on_error=False,
        )

    def _backtest_worker(self, symbol: str, fast: int, slow: int):
        def _run():
            history = get_history(symbol, BACKTEST_YEARS)
            result = run_backtest(history, fast=fast, slow=slow)
            span_days = (history.index[-1] - history.index[0]).days
            note = ""
            if span_days < 365 * 8:
                note = (
                    f"History starts {history.index[0]:%Y-%m-%d} "
                    f"({span_days / 365.25:.1f}y), shorter than 10 years."
                )
            return result, note

        self.run_worker(
            lambda: self._work("backtest", _run),
            thread=True,
            exclusive=True,
            group="backtest",
            exit_on_error=False,
        )

    def on__ready(self, event: _Ready) -> None:
        if event.name == "world":
            self.query_one(WorldPanel).show(event.payload.quotes, event.payload.footer)
            self._mark("world", "ready")
            if self._status.startswith("Refreshing") or self._status.startswith("Loading world"):
                self._set_status("World markets updated")
            return
        if event.name == "news":
            title, items = event.payload
            self.query_one(NewsPanel).show(title, render_news(items))
            self._mark("news", "ready")
            self._set_status(title)
            return
        if event.name == "chart":
            symbol, frame = event.payload
            self.query_one(ChartPanel).show_chart(frame, symbol)
            self._mark("chart", "ready")
            self._set_status(f"{symbol} GP  {len(frame)} daily bars")
            return
        if event.name == "des":
            info = event.payload
            self.query_one(ChartPanel).show_text(f"DES  {info.ticker}", render_description(info))
            self._mark("chart", "ready")
            self._set_status(f"{info.ticker} DES")
            return
        if event.name == "backtest":
            result, note = event.payload
            self.query_one(BacktestPanel).show_result(result, note)
            self._mark("backtest", "ready")
            oos = result.strategy_oos.total_return * 100
            self._set_status(f"BT out-of-sample return {oos:+.2f}%  (trust this)")

    def on__failed(self, event: _Failed) -> None:
        self.errors[event.name] = event.message
        if event.name == "world":
            self.query_one(WorldPanel).show_message(event.message, error=True)
            self._mark("world", "error", event.message)
        elif event.name == "news":
            self.query_one(NewsPanel).show_error(event.message)
            self._mark("news", "error", event.message)
        elif event.name in {"chart", "des"}:
            self.query_one(ChartPanel).show_error("CHART", event.message)
            self._mark("chart", "error", event.message)
        elif event.name == "backtest":
            self.query_one(BacktestPanel).show_error(event.message)
            self._mark("backtest", "error", event.message)
        self._set_status(event.message, error=True)

    def _mark(self, name: str, state: str, error: str = "") -> None:
        self.state[name] = state
        if error:
            self.errors[name] = error
        if state in {"ready", "error"}:
            self.ready[name] = self.ready.get(name, 0) + 1

    def _set_status(self, message: str, error: bool = False) -> None:
        self._status = message
        self._status_error = error
        self._paint_status()

    def _paint_status(self) -> None:
        from rich.text import Text

        clock = datetime.now(timezone.utc).strftime("%H:%M:%SZ")
        text = Text()
        text.append(clock + "  ", style="#aa7700")
        text.append(self._status, style="#ff5252" if self._status_error else "#ffb000")
        status = self.query_one("#status", Static)
        status.update(text)


def main() -> None:
    # OpenBB is imported lazily by the first data worker, after the first frame
    # is on screen. Importing it here would hold the screen blank for the whole
    # import (tens of seconds on a 0.1 CPU Render free instance).
    TerminalApp().run()
