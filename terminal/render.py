"""Rich text for the amber panels."""

from __future__ import annotations

from datetime import datetime

from rich.text import Text

from terminal.backtest.engine import BacktestResult
from terminal.data.market import Description, NewsItem, Quote

AMBER = "#ffb000"
DIM = "#aa7700"
GREEN = "#00e676"
RED = "#ff5252"
PALE = "#ffe08a"


def render_help() -> Text:
    text = Text()
    text.append("AMBER\n", style=f"bold {AMBER}")
    text.append("personal market terminal\n\n", style=DIM)
    rows = (
        ("NVDA GP", "daily candles, 50- and 200-day averages"),
        ("NVDA HP", "same chart"),
        ("NVDA DES", "quote, profile, SEC filings"),
        ("NVDA N", "company headlines"),
        ("N", "market headlines"),
        ("WEI", "refresh world markets"),
        ("NVDA BT", "50/200 crossover vs buy & hold"),
        ("NVDA BT 20 100", "custom fast / slow windows"),
        ("HELP", "this list"),
        ("Q", "quit"),
    )
    for command, blurb in rows:
        text.append(f"  {command:<16}", style=f"bold {AMBER}")
        text.append(blurb + "\n", style=AMBER)
    text.append("\nEnter runs the line. Up and Down walk history.\n", style=DIM)
    text.append("Fills use the next bar's open. ", style=DIM)
    text.append("Out-of-sample (last 30%) is the number to trust.\n", style=f"bold {AMBER}")
    return text


def render_quotes_footer(footer: str) -> Text:
    return Text(footer, style=DIM)


def quote_last(row: Quote) -> str:
    if row.kind == "note":
        return row.note or "—"
    if row.last is None:
        return "—"
    if row.kind == "yield":
        return f"{row.last * 100:.2f}%"
    if abs(row.last) >= 1000:
        return f"{row.last:,.2f}"
    if abs(row.last) >= 10:
        return f"{row.last:,.2f}"
    return f"{row.last:.4f}"


def quote_change(row: Quote) -> Text:
    if row.kind == "note" or row.change is None:
        return Text("—", style=DIM)
    if row.kind == "yield":
        bps = row.change * 10_000
        style = GREEN if bps > 0.05 else RED if bps < -0.05 else AMBER
        return Text(f"{bps:+.1f}bp", style=style)
    style = GREEN if row.change > 0 else RED if row.change < 0 else AMBER
    return Text(f"{row.change * 100:+.2f}%", style=style)


def render_news(items: tuple[NewsItem, ...]) -> Text:
    text = Text()
    if not items:
        text.append("No headlines.\n", style=DIM)
        return text
    for item in items:
        when = _stamp(item.published)
        text.append(f"{when}  ", style=DIM)
        text.append(item.source + "\n", style=DIM)
        text.append(item.title + "\n", style=AMBER)
        if item.summary:
            text.append(item.summary + "\n", style=DIM)
        text.append("\n")
    return text


def render_description(info: Description) -> Text:
    text = Text()
    text.append(f"{info.ticker}  ", style=f"bold {AMBER}")
    text.append(info.name, style=AMBER)
    if info.exchange:
        text.append(f"  {info.exchange}", style=DIM)
    text.append("\n")
    if info.last is not None:
        change = None
        if info.prev_close:
            change = info.last / info.prev_close - 1
        text.append(_px(info.last), style=_dir(change))
        if change is not None:
            text.append(f"  {change * 100:+.2f}%", style=_dir(change))
        text.append(f"  {info.currency}\n", style=DIM)
    bits = [
        ("Open", info.open),
        ("High", info.high),
        ("Low", info.low),
        ("Prev", info.prev_close),
    ]
    for label, value in bits:
        if value is None:
            continue
        text.append(f"{label} ", style=DIM)
        text.append(f"{_px(value)}  ", style=AMBER)
    text.append("\n")
    if info.volume is not None:
        text.append("Vol ", style=DIM)
        text.append(f"{_compact(info.volume)}  ", style=AMBER)
    if info.market_cap is not None:
        text.append("Mkt cap ", style=DIM)
        text.append(f"{_compact(info.market_cap)}  ", style=AMBER)
    if info.beta is not None:
        text.append("Beta ", style=DIM)
        text.append(f"{info.beta:.2f}  ", style=AMBER)
    text.append("\n")
    if info.sma50 is not None or info.sma200 is not None:
        text.append("SMA50 ", style=DIM)
        text.append(f"{_px(info.sma50) if info.sma50 else '—'}  ", style=PALE)
        text.append("SMA200 ", style=DIM)
        text.append(f"{_px(info.sma200) if info.sma200 else '—'}\n", style="white")
    meta = "  ·  ".join(part for part in (info.sector, info.industry, info.employees and f"{info.employees} employees") if part)
    if meta:
        text.append(meta + "\n", style=DIM)
    if info.summary:
        text.append("\n" + info.summary + "\n", style=AMBER)
    text.append("\nSEC FILINGS\n", style=f"bold {AMBER}")
    if info.filings:
        for filing in info.filings:
            text.append(f"{filing.filed}  ", style=DIM)
            text.append(f"{filing.form:<8}", style=f"bold {AMBER}")
            text.append(f"{filing.description}\n", style=AMBER)
    elif not any(note.startswith("SEC") for note in info.notes):
        text.append("None returned.\n", style=DIM)
    for note in info.notes:
        text.append(note + "\n", style=RED)
    return text


def render_backtest(result: BacktestResult, note: str = "", compact: bool = False) -> Text:
    if compact:
        return _render_backtest_compact(result, note)
    text = Text()
    text.append(
        f"{result.fast}/{result.slow} SMA crossover   vs   buy & hold\n",
        style=f"bold {AMBER}",
    )
    text.append(
        f"signal at the close  ·  fill next open  ·  "
        f"fee {result.fees * 100:.2f}%  ·  slip {result.slippage * 100:.2f}%\n",
        style=DIM,
    )
    text.append("OUT OF SAMPLE is the number to trust", style=f"bold {AMBER}")
    text.append(f"   (last {100 - result.is_fraction * 100:.0f}%)\n\n", style=DIM)

    oos = result.strategy_oos
    ins = result.strategy_is
    text.append(f"{'':<14}{'OUT OF SAMPLE':<22}{'IN SAMPLE'}\n", style=f"bold {AMBER}")
    text.append(
        f"{'':<14}{_span(oos):<22}{_span(ins)}\n",
        style=DIM,
    )
    rows = (
        ("Return", result.strategy_oos.total_return, result.strategy_is.total_return, True),
        ("Buy & hold", result.hold_oos.total_return, result.hold_is.total_return, True),
        ("CAGR", result.strategy_oos.cagr, result.strategy_is.cagr, True),
        ("Sharpe", result.strategy_oos.sharpe, result.strategy_is.sharpe, False),
        ("Max DD", result.strategy_oos.max_drawdown, result.strategy_is.max_drawdown, True),
        ("Fills", float(result.strategy_oos.fills), float(result.strategy_is.fills), False),
        ("Fees", result.strategy_oos.fees, result.strategy_is.fees, False),
    )
    for label, left, right, signed in rows:
        text.append(f"{label:<14}", style=DIM if label != "Return" else f"bold {AMBER}")
        text.append(f"{_metric(label, left, signed):<22}", style=_metric_style(label, left, emphasize=True))
        text.append(f"{_metric(label, right, signed)}\n", style=_metric_style(label, right, emphasize=False))

    text.append("\n")
    text.append("strat ", style=DIM)
    text.append(_spark(result.spark_strategy) + "\n", style=AMBER)
    text.append("b&h   ", style=DIM)
    text.append(_spark(result.spark_hold) + "\n", style=PALE)
    cut = int(round(result.oos_start_fraction * max(len(result.spark_strategy) - 1, 1)))
    text.append("      " + " " * cut + "▲ OOS\n", style=f"bold {AMBER}")
    if note:
        text.append(note + "\n", style=DIM)
    text.append(
        "Cash until the first cross. Buy & hold is invested from the first open.\n",
        style=DIM,
    )
    return text


def _render_backtest_compact(result: BacktestResult, note: str) -> Text:
    """Single column so a ~40-column phone can read the out-of-sample figures."""
    text = Text()
    text.append(f"{result.fast}/{result.slow} vs buy & hold\n", style=f"bold {AMBER}")
    text.append(
        f"next open · fee {result.fees * 100:.2f}% · slip {result.slippage * 100:.2f}%\n",
        style=DIM,
    )
    _compact_block(text, "OUT OF SAMPLE  ◀ TRUST", result.strategy_oos, result.hold_oos, trusted=True)
    text.append("\n")
    _compact_block(text, "IN SAMPLE", result.strategy_is, result.hold_is, trusted=False)
    spark_w = 24
    text.append("\nstrat ", style=DIM)
    text.append(_spark(result.spark_strategy)[:spark_w] + "\n", style=AMBER)
    text.append("b&h   ", style=DIM)
    text.append(_spark(result.spark_hold)[:spark_w] + "\n", style=PALE)
    if note:
        text.append(note + "\n", style=DIM)
    return text


def _compact_block(text: Text, title: str, strategy, hold, trusted: bool) -> None:
    text.append(title + "\n", style=f"bold {AMBER}" if trusted else DIM)
    text.append(f"{_span(strategy)}\n", style=DIM)
    rows = (
        ("Return", strategy.total_return, True),
        ("Buy & hold", hold.total_return, True),
        ("CAGR", strategy.cagr, True),
        ("Sharpe", strategy.sharpe, False),
        ("Max DD", strategy.max_drawdown, True),
        ("Fills", float(strategy.fills), False),
        ("Fees", strategy.fees, False),
    )
    for label, value, signed in rows:
        text.append(f"{label:<12}", style=f"bold {AMBER}" if label == "Return" and trusted else DIM)
        text.append(_metric(label, value, signed) + "\n", style=_metric_style(label, value, emphasize=trusted and label == "Return"))


def render_error(message: str) -> Text:
    text = Text()
    text.append("ERROR\n", style=f"bold {RED}")
    text.append(message + "\n", style=RED)
    return text


def chart_meta(ticker: str, frame, compact: bool = False) -> Text:
    last = float(frame["close"].iloc[-1])
    prev = float(frame["close"].iloc[-2]) if len(frame) > 1 else last
    change = last / prev - 1 if prev else 0.0
    sma50 = _last_finite(frame, "sma50")
    sma200 = _last_finite(frame, "sma200")
    text = Text()
    text.append(f"{ticker} ", style=f"bold {AMBER}")
    text.append(f"{_px(last)} {change * 100:+.2f}%", style=_dir(change))
    if compact:
        text.append(f"  {pd_date(frame.index[-1])}\n", style=DIM)
        text.append("SMA50 ", style=DIM)
        text.append(_px(sma50) if sma50 is not None else "—", style=PALE)
        text.append("  SMA200 ", style=DIM)
        text.append(_px(sma200) if sma200 is not None else "—", style="white")
        return text
    text.append(f"   {pd_date(frame.index[-1])}", style=DIM)
    text.append("   SMA50 ", style=DIM)
    text.append(_px(sma50) if sma50 is not None else "—", style=PALE)
    text.append("   SMA200 ", style=DIM)
    text.append(_px(sma200) if sma200 is not None else "—", style="white")
    return text


def _last_finite(frame, column: str):
    if column not in frame.columns:
        return None
    series = frame[column].dropna()
    if series.empty:
        return None
    return float(series.iloc[-1])


def pd_date(value) -> str:
    import pandas as pd

    return pd.Timestamp(value).strftime("%Y-%m-%d")


def _stamp(value: datetime | None) -> str:
    if value is None:
        return "-- -- --:--"
    try:
        return value.strftime("%m-%d %H:%M")
    except (ValueError, TypeError):
        return "-- -- --:--"


def _px(value: float | None) -> str:
    if value is None:
        return "—"
    if abs(value) >= 1000:
        return f"{value:,.2f}"
    if abs(value) >= 10:
        return f"{value:,.2f}"
    return f"{value:.4f}"


def _compact(value: float) -> str:
    magnitude = abs(value)
    for suffix, scale in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if magnitude >= scale:
            return f"{value / scale:.2f}{suffix}"
    return f"{value:,.0f}"


def _dir(change: float | None) -> str:
    if change is None or abs(change) < 1e-12:
        return AMBER
    return GREEN if change > 0 else RED


def _span(stats) -> str:
    return f"{stats.start:%Y-%m} → {stats.end:%Y-%m}"


def _metric(label: str, value: float, signed: bool) -> str:
    if label == "Fills":
        return f"{int(value)}"
    if label == "Fees":
        return f"${value:,.0f}"
    if label == "Sharpe":
        return f"{value:.2f}"
    return f"{value * 100:+.2f}%" if signed else f"{value * 100:.2f}%"


def _metric_style(label: str, value: float, emphasize: bool) -> str:
    weight = "bold " if emphasize else ""
    if label in {"Fills", "Fees", "Sharpe"}:
        return f"{weight}{AMBER}"
    if label == "Max DD":
        return f"{weight}{RED}"
    return f"{weight}{GREEN}" if value >= 0 else f"{weight}{RED}"


def _spark(values: tuple[float, ...]) -> str:
    if not values:
        return ""
    blocks = "▁▂▃▄▅▆▇█"
    low = min(values)
    high = max(values)
    span = high - low or 1.0
    chars = []
    for value in values:
        slot = int((value - low) / span * (len(blocks) - 1))
        chars.append(blocks[max(0, min(len(blocks) - 1, slot))])
    return "".join(chars)
