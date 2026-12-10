"""The four terminal panels and the command line."""

from __future__ import annotations

import pandas as pd
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Static
from rich.text import Text
from textual_plotext import PlotextPlot

from terminal.backtest.engine import BacktestResult
from terminal.data.market import Quote
from terminal.render import (
    AMBER,
    DIM,
    chart_meta,
    quote_change,
    quote_last,
    render_backtest,
    render_error,
    render_help,
)


class AmberPlot(PlotextPlot):
    """Candles stay green/red; the axes stay black and amber."""

    def render(self) -> Text:
        if self.size.width < 4 or self.size.height < 4:
            return Text("")
        self.plt.plotsize(self.size.width, self.size.height)
        self.plt._set_size(self.size.width, self.size.height)
        self.plt.canvas_color("black")
        self.plt.axes_color("black")
        self.plt.ticks_color("orange")
        return Text.from_ansi(self.plt.build())


class CommandInput(Input):
    """Single-line command field with Up/Down history."""

    BINDINGS = [
        Binding("up", "history_prev", show=False, priority=True),
        Binding("down", "history_next", show=False, priority=True),
    ]

    def __init__(self) -> None:
        super().__init__(
            placeholder="NVDA GP",
            id="command",
        )
        self._history: list[str] = []
        self._pos: int | None = None

    def remember(self, text: str) -> None:
        if text and (not self._history or self._history[-1] != text):
            self._history.append(text)
        self._pos = None

    def action_history_prev(self) -> None:
        if not self._history:
            return
        self._pos = len(self._history) - 1 if self._pos is None else max(0, self._pos - 1)
        self.value = self._history[self._pos]
        self.cursor_position = len(self.value)

    def action_history_next(self) -> None:
        if self._pos is None:
            return
        if self._pos >= len(self._history) - 1:
            self._pos = None
            self.value = ""
            return
        self._pos += 1
        self.value = self._history[self._pos]
        self.cursor_position = len(self.value)


class ShortcutBar(Horizontal):
    """Tappable WEI / GP / N / BT / DES. Hidden on a wide terminal."""

    def compose(self):
        yield Button("WEI", id="go-wei", classes="shortcut")
        yield Button("GP", id="go-gp", classes="shortcut")
        yield Button("N", id="go-n", classes="shortcut")
        yield Button("BT", id="go-bt", classes="shortcut")
        yield Button("DES", id="go-des", classes="shortcut")


class CommandBar(Horizontal):
    def compose(self):
        yield Static("AMBER >", id="prompt")
        yield CommandInput()


class WorldPanel(Vertical):
    def compose(self):
        table = DataTable(
            id="world-table",
            show_header=True,
            show_row_labels=False,
            zebra_stripes=False,
            cursor_type="none",
        )
        table.can_focus = False
        table.show_cursor = False
        yield table
        yield Static("", id="world-foot")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.cell_padding = 1
        table.add_column("Name", width=11)
        table.add_column("Last", width=11)
        table.add_column("%", width=8)
        self.show_message("Loading world markets…")

    def show(self, quotes: tuple[Quote, ...], footer: str) -> None:
        table = self.query_one(DataTable)
        table.clear()
        seen: set[str] = set()
        for row in quotes:
            if row.group not in seen:
                seen.add(row.group)
                table.add_row(Text(row.group, style=f"bold {AMBER}"), "", "")
            table.add_row(row.label, quote_last(row), quote_change(row))
        self.query_one("#world-foot", Static).update(Text(footer, style=DIM))
        self.remove_class("failed")

    def show_message(self, message: str, error: bool = False) -> None:
        self.query_one("#world-foot", Static).update(
            Text(message, style="#ff5252" if error else DIM)
        )
        if error:
            self.add_class("failed")


class ChartPanel(Vertical):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._frame = None
        self._ticker = ""

    def compose(self):
        meta = Static("", id="chart-meta")
        meta.display = False
        yield meta
        plot = AmberPlot(id="chart-plot")
        plot.can_focus = False
        plot.display = False
        yield plot
        with VerticalScroll(id="chart-scroll"):
            yield Static(render_help(), id="chart-body")

    def show_text(self, title: str, body: Text) -> None:
        self._frame = None
        self.border_title = title
        self.query_one("#chart-meta", Static).display = False
        self.query_one("#chart-plot", PlotextPlot).display = False
        self.query_one("#chart-scroll", VerticalScroll).display = True
        body_widget = self.query_one("#chart-body", Static)
        body_widget.update(body)
        self.query_one("#chart-scroll", VerticalScroll).scroll_home(animate=False)
        self.remove_class("failed")

    def show_error(self, title: str, message: str) -> None:
        self.show_text(title, render_error(message))
        self.add_class("failed")

    def show_chart(self, frame: pd.DataFrame, ticker: str) -> None:
        plotted = frame.copy()
        plotted["sma50"] = plotted["close"].rolling(50).mean()
        plotted["sma200"] = plotted["close"].rolling(200).mean()
        self._frame = plotted
        self._ticker = ticker
        self.border_title = f"GP  {ticker}  DAILY"
        meta = self.query_one("#chart-meta", Static)
        compact = self.size.width < 72
        meta.display = True
        meta.styles.height = 2 if compact else 1
        meta.update(chart_meta(ticker, plotted, compact=compact))
        self.query_one("#chart-scroll", VerticalScroll).display = False
        self.query_one("#chart-plot", PlotextPlot).display = True
        self.remove_class("failed")
        self.call_after_refresh(self._draw)

    def on_resize(self, _event=None) -> None:
        if self._frame is None:
            return
        meta = self.query_one("#chart-meta", Static)
        if meta.display:
            compact = self.size.width < 72
            meta.styles.height = 2 if compact else 1
            meta.update(chart_meta(self._ticker, self._frame, compact=compact))
        if self.query_one("#chart-plot", PlotextPlot).display:
            self._draw()

    def _draw(self) -> None:
        frame = self._frame
        plot = self.query_one("#chart-plot", PlotextPlot)
        if frame is None or not plot.display:
            return
        width = plot.size.width
        height = plot.size.height
        if width < 24 or height < 8:
            return
        count = max(24, min(len(frame), max(36, (width - 14) // 2)))
        view = frame.tail(count)
        try:
            plt = plot.plt
            plt.clear_data()
            xs = list(range(len(view)))
            data = {
                "Open": view["open"].astype(float).tolist(),
                "Close": view["close"].astype(float).tolist(),
                "High": view["high"].astype(float).tolist(),
                "Low": view["low"].astype(float).tolist(),
            }
            plt.candlestick(xs, data, colors=["green", "red"], label="OHLC")
            self._line(plt, xs, view["sma50"], (255, 176, 0), "SMA50")
            self._line(plt, xs, view["sma200"], (255, 255, 255), "SMA200")
            step = max(1, len(xs) // 4)
            ticks = xs[::step]
            if ticks[-1] != xs[-1]:
                ticks.append(xs[-1])
            labels = [view.index[i].strftime("%m-%d") for i in ticks]
            plt.xticks(ticks, labels)
            lows = [float(view["low"].min())]
            highs = [float(view["high"].max())]
            for column in ("sma50", "sma200"):
                finite = view[column].dropna()
                if not finite.empty:
                    lows.append(float(finite.min()))
                    highs.append(float(finite.max()))
            pad = (max(highs) - min(lows)) * 0.06 or 1.0
            plt.ylim(min(lows) - pad, max(highs) + pad)
            plt.grid(False)
            plot.refresh()
        except Exception as exc:  # noqa: BLE001 - keep the panel up if plotext balks
            self.show_error(f"GP  {self._ticker}", f"Chart failed to draw: {exc}")

    @staticmethod
    def _line(plt, xs: list[int], series: pd.Series, color, label: str) -> None:
        pairs = [
            (x, float(value))
            for x, value in zip(xs, series.tolist())
            if value == value
        ]
        if len(pairs) < 2:
            return
        plt.plot(
            [pair[0] for pair in pairs],
            [pair[1] for pair in pairs],
            color=color,
            label=label,
        )


class NewsPanel(VerticalScroll):
    def compose(self):
        yield Static("Loading headlines…", id="news-body")

    def show(self, title: str, body: Text) -> None:
        self.border_title = title
        self.query_one("#news-body", Static).update(body)
        self.remove_class("failed")
        self.scroll_home(animate=False)

    def show_error(self, message: str) -> None:
        self.border_title = "NEWS"
        self.query_one("#news-body", Static).update(render_error(message))
        self.add_class("failed")


class BacktestPanel(VerticalScroll):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._result: BacktestResult | None = None
        self._note = ""

    def compose(self):
        yield Static(self._idle(), id="bt-body")

    def show_loading(self, ticker: str, fast: int, slow: int) -> None:
        self.border_title = f"BT  {ticker}"
        self.query_one("#bt-body", Static).update(
            Text(
                f"Running {ticker}  {fast}/{slow} vs buy & hold…\n"
                "The first run compiles, then it is quick.",
                style=AMBER,
            )
        )
        self.remove_class("failed")

    def show_result(self, result: BacktestResult, note: str) -> None:
        self._result = result
        self._note = note
        self.border_title = f"BT  {result.fast}/{result.slow}   OOS ◀ TRUST"
        self._paint()
        self.remove_class("failed")
        self.scroll_home(animate=False)

    def on_resize(self, _event=None) -> None:
        if self._result is not None:
            self._paint()

    def _paint(self) -> None:
        compact = self.size.width < 72
        self.query_one("#bt-body", Static).update(
            render_backtest(self._result, self._note, compact=compact)
        )

    def show_error(self, message: str) -> None:
        self.border_title = "BT"
        self.query_one("#bt-body", Static).update(render_error(message))
        self.add_class("failed")

    @staticmethod
    def _idle() -> Text:
        text = Text()
        text.append("BACKTEST\n", style=f"bold {AMBER}")
        text.append("NVDA BT\n", style=AMBER)
        text.append("50/200 SMA crossover against buy & hold.\n", style=DIM)
        text.append("0.1% fee and 0.1% slippage. Next-bar open.\n", style=DIM)
        text.append("In-sample is the first 70%. ", style=DIM)
        text.append("Trust the out-of-sample 30%.\n", style=f"bold {AMBER}")
        return text
