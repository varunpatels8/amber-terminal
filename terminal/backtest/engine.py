"""SMA crossover backtest on top of vectorbt.

Rules, all of which the tests pin down:

* A signal is known only after that bar's close. The fast and slow simple
  moving averages use the close, and a cross is detected by comparing
  today's averages with yesterday's.
* The order is filled on the **next** bar's open. vectorbt fills on the bar
  where the signal sits, at the ``price`` series, so the signals passed in
  are shifted forward by one bar and ``price`` is the open.
* Fees are 0.1% of fill notional. Slippage is 0.1% and worsens the fill
  (buys higher, sells lower). Both are vectorbt's ``fees`` and ``slippage``.
* The same path is scored twice: the first 70% of bars are in-sample, the
  last 30% are out-of-sample. Out-of-sample is the number to trust. The
  strategy is not refit on either window; 50/200 (or the windows you pass)
  is fixed. Indicators at the start of the out-of-sample window may use
  earlier closes, which is history, not lookahead.
* Buy and hold buys the first bar's open, with the same fee and slippage,
  and never sells. Its mark-to-market uses each bar's close, same as the
  strategy.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np
import pandas as pd

from terminal.constants import (
    FAST_WINDOW,
    FEE_RATE,
    INIT_CASH,
    IS_FRACTION,
    SLIPPAGE_RATE,
    SLOW_WINDOW,
)


class BacktestError(ValueError):
    """The backtest could not be run on this history."""


@dataclass(frozen=True)
class Fill:
    """One executed order."""

    timestamp: pd.Timestamp
    side: str
    price: float
    size: float
    fees: float


@dataclass(frozen=True)
class PeriodStats:
    """Performance over one slice of the equity curve."""

    label: str
    trusted: bool
    bars: int
    start: pd.Timestamp
    end: pd.Timestamp
    total_return: float
    cagr: float
    sharpe: float
    max_drawdown: float
    fills: int
    fees: float


@dataclass(frozen=True)
class BacktestResult:
    """Strategy and buy-and-hold, each split into in-sample and out-of-sample."""

    fast: int
    slow: int
    fees: float
    slippage: float
    is_fraction: float
    init_cash: float
    strategy_is: PeriodStats
    strategy_oos: PeriodStats
    hold_is: PeriodStats
    hold_oos: PeriodStats
    strategy_total_return: float
    hold_total_return: float
    strategy_fills: tuple[Fill, ...]
    hold_fills: tuple[Fill, ...]
    spark_strategy: tuple[float, ...]
    spark_hold: tuple[float, ...]
    oos_start_fraction: float


def run_backtest(
    ohlc: pd.DataFrame,
    fast: int = FAST_WINDOW,
    slow: int = SLOW_WINDOW,
    fees: float = FEE_RATE,
    slippage: float = SLIPPAGE_RATE,
    is_fraction: float = IS_FRACTION,
    init_cash: float = INIT_CASH,
) -> BacktestResult:
    """Run the crossover and a buy-and-hold on the same daily bars."""
    if fast < 2 or slow <= fast:
        raise BacktestError("SMA windows must satisfy 2 <= fast < slow.")
    if not 0 < is_fraction < 1:
        raise BacktestError("In-sample fraction must be between 0 and 1.")
    if fees < 0 or slippage < 0:
        raise BacktestError("Fees and slippage cannot be negative.")

    frame = _prepare(ohlc)
    if len(frame) < slow + 1:
        raise BacktestError(
            f"Need at least {slow + 1} daily bars for a {fast}/{slow} "
            f"crossover; got {len(frame)}."
        )

    close = frame["close"]
    open_ = frame["open"]
    golden, death = _crossover(close, fast, slow)
    # Signal at the close of bar t is tradable at the open of bar t+1.
    entries = golden.shift(1, fill_value=False).astype(bool)
    exits = death.shift(1, fill_value=False).astype(bool)

    strategy = _simulate(close, entries, exits, open_, fees, slippage, init_cash)
    hold_entries = pd.Series(False, index=close.index)
    hold_entries.iloc[0] = True
    hold_exits = pd.Series(False, index=close.index)
    holding = _simulate(close, hold_entries, hold_exits, open_, fees, slippage, init_cash)

    cut = int(len(frame) * is_fraction)
    cut = min(max(cut, 1), len(frame) - 1)

    strategy_equity = _equity(strategy, close)
    hold_equity = _equity(holding, close)
    strategy_fills = tuple(_fills(strategy))
    hold_fills = tuple(_fills(holding))

    return BacktestResult(
        fast=fast,
        slow=slow,
        fees=fees,
        slippage=slippage,
        is_fraction=is_fraction,
        init_cash=init_cash,
        strategy_is=_stats(
            "In sample", False, strategy_equity, strategy_fills, init_cash, 0, cut
        ),
        strategy_oos=_stats(
            "Out of sample",
            True,
            strategy_equity,
            strategy_fills,
            init_cash,
            cut,
            len(frame),
        ),
        hold_is=_stats(
            "In sample", False, hold_equity, hold_fills, init_cash, 0, cut
        ),
        hold_oos=_stats(
            "Out of sample", True, hold_equity, hold_fills, init_cash, cut, len(frame)
        ),
        strategy_total_return=_total(strategy_equity, init_cash),
        hold_total_return=_total(hold_equity, init_cash),
        strategy_fills=strategy_fills,
        hold_fills=hold_fills,
        spark_strategy=tuple(_spark(strategy_equity)),
        spark_hold=tuple(_spark(hold_equity)),
        oos_start_fraction=cut / len(frame),
    )


def _prepare(ohlc: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(ohlc, pd.DataFrame) or ohlc.empty:
        raise BacktestError("Price history is empty.")
    frame = ohlc.copy()
    frame.columns = [str(column).lower() for column in frame.columns]
    missing = [name for name in ("open", "high", "low", "close") if name not in frame.columns]
    if missing:
        raise BacktestError(f"Price history is missing {', '.join(missing)}.")
    frame = frame[["open", "high", "low", "close"]].apply(pd.to_numeric, errors="coerce")
    frame.index = pd.to_datetime(frame.index, utc=True).tz_convert(None)
    frame = frame.sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    frame = frame.replace([np.inf, -np.inf], np.nan).dropna()
    if frame.empty:
        raise BacktestError("Price history has no finite OHLC rows.")
    return frame


def _crossover(close: pd.Series, fast: int, slow: int) -> tuple[pd.Series, pd.Series]:
    fast_ma = close.rolling(fast, min_periods=fast).mean()
    slow_ma = close.rolling(slow, min_periods=slow).mean()
    prev_fast = fast_ma.shift(1)
    prev_slow = slow_ma.shift(1)
    valid = fast_ma.notna() & slow_ma.notna() & prev_fast.notna() & prev_slow.notna()
    golden = (valid & (fast_ma > slow_ma) & (prev_fast <= prev_slow)).astype(bool)
    death = (valid & (fast_ma < slow_ma) & (prev_fast >= prev_slow)).astype(bool)
    return golden, death


class _Orders:
    def __init__(self, records: pd.DataFrame) -> None:
        self.records_readable = records


class _LightPortfolio:
    """Long-only, all-in simulation with the same fill rules as vectorbt's from_signals."""

    def __init__(self, equity: pd.Series, records: pd.DataFrame) -> None:
        self._equity = equity
        self.orders = _Orders(records)

    def value(self) -> pd.Series:
        return self._equity


def _simulate_light(
    close: pd.Series,
    entries: pd.Series,
    exits: pd.Series,
    price: pd.Series,
    fees: float,
    slippage: float,
    init_cash: float,
) -> _LightPortfolio:
    closes = close.to_numpy(dtype="float64")
    prices = price.to_numpy(dtype="float64")
    buy = entries.to_numpy(dtype=bool)
    sell = exits.to_numpy(dtype=bool)
    cash = float(init_cash)
    shares = 0.0
    equity = np.empty(len(closes), dtype="float64")
    rows: list[tuple] = []
    for i in range(len(closes)):
        want_buy, want_sell = bool(buy[i]), bool(sell[i])
        if want_buy and want_sell:
            want_buy = want_sell = False
        if want_buy and shares == 0.0:
            fill = prices[i] * (1.0 + slippage)
            size = cash / (fill * (1.0 + fees))
            fee = size * fill * fees
            cash -= size * fill + fee
            shares = size
            rows.append((close.index[i], "Buy", fill, size, fee))
        elif want_sell and shares > 0.0:
            fill = prices[i] * (1.0 - slippage)
            fee = shares * fill * fees
            cash += shares * fill - fee
            rows.append((close.index[i], "Sell", fill, shares, fee))
            shares = 0.0
        equity[i] = cash + shares * closes[i]
    records = pd.DataFrame(rows, columns=["Timestamp", "Side", "Price", "Size", "Fees"])
    return _LightPortfolio(pd.Series(equity, index=close.index), records)


def _simulate(
    close: pd.Series,
    entries: pd.Series,
    exits: pd.Series,
    price: pd.Series,
    fees: float,
    slippage: float,
    init_cash: float,
):
    # vectorbt pulls in numba/scipy/plotly (+220 MB), which a 512 MB host cannot spare.
    # The light engine matches it fill for fill (see tests); set AMBER_ENGINE=vectorbt to use vectorbt.
    if os.environ.get("AMBER_ENGINE", "light").lower() != "vectorbt":
        return _simulate_light(close, entries, exits, price, fees, slippage, init_cash)
    import vectorbt as vbt

    return vbt.Portfolio.from_signals(
        close,
        entries,
        exits,
        price=price,
        fees=fees,
        slippage=slippage,
        init_cash=init_cash,
        direction="longonly",
    )


def _equity(portfolio, close: pd.Series) -> pd.Series:
    equity = portfolio.value()
    if isinstance(equity, pd.DataFrame):
        equity = equity.iloc[:, 0]
    equity = pd.Series(equity.to_numpy(), index=close.index, dtype="float64")
    if len(equity) != len(close) or not np.isfinite(equity.to_numpy()).all():
        raise BacktestError("Backtest equity curve is unusable.")
    return equity


def _fills(portfolio) -> list[Fill]:
    records = portfolio.orders.records_readable
    if records is None or len(records) == 0:
        return []
    frame = records.copy()
    frame.columns = [str(column).strip().lower().replace(" ", "_") for column in frame.columns]
    stamp_col = "timestamp" if "timestamp" in frame.columns else "fill_index"
    if stamp_col not in frame.columns:
        raise BacktestError(f"Unexpected order columns: {list(frame.columns)}")
    fills: list[Fill] = []
    for _, row in frame.iterrows():
        fills.append(
            Fill(
                timestamp=pd.Timestamp(row[stamp_col]),
                side=str(row["side"]),
                price=float(row["price"]),
                size=float(row["size"]),
                fees=float(row["fees"]),
            )
        )
    return fills


def _stats(
    label: str,
    trusted: bool,
    equity: pd.Series,
    fills: tuple[Fill, ...] | list[Fill],
    init_cash: float,
    start: int,
    end: int,
) -> PeriodStats:
    segment = equity.iloc[start:end]
    base = init_cash if start == 0 else float(equity.iloc[start - 1])
    last = float(segment.iloc[-1])
    total = last / base - 1.0 if base > 0 else 0.0
    path = [base, *[float(value) for value in segment.to_numpy()]]
    window_index = equity.index[start:end]
    in_window = [
        fill
        for fill in fills
        if _in_index(fill.timestamp, window_index)
    ]
    return PeriodStats(
        label=label,
        trusted=trusted,
        bars=int(end - start),
        start=pd.Timestamp(window_index[0]),
        end=pd.Timestamp(window_index[-1]),
        total_return=float(total),
        cagr=_cagr(total, window_index[0], window_index[-1], len(segment)),
        sharpe=_sharpe(path),
        max_drawdown=_max_drawdown(path),
        fills=len(in_window),
        fees=float(sum(fill.fees for fill in in_window)),
    )


def _day(value) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert("UTC").tz_localize(None)
    return stamp.normalize()


def _in_index(timestamp: pd.Timestamp, index: pd.Index) -> bool:
    day = _day(timestamp)
    return any(_day(item) == day for item in index)


def _total(equity: pd.Series, init_cash: float) -> float:
    if init_cash <= 0:
        return 0.0
    return float(equity.iloc[-1] / init_cash - 1.0)


def _cagr(total_return: float, start, end, bars: int) -> float:
    days = (pd.Timestamp(end) - pd.Timestamp(start)).days
    years = days / 365.25 if days > 0 else bars / 252.0
    if years <= 0:
        return 0.0
    growth = 1.0 + total_return
    if growth <= 0:
        return -1.0
    return float(growth ** (1.0 / years) - 1.0)


def _sharpe(path: list[float]) -> float:
    if len(path) < 3:
        return 0.0
    returns = np.diff(path) / np.asarray(path[:-1])
    returns = returns[np.isfinite(returns)]
    if len(returns) < 2:
        return 0.0
    vol = float(returns.std(ddof=1))
    if vol == 0:
        return 0.0
    return float(returns.mean() / vol * np.sqrt(252))


def _max_drawdown(path: list[float]) -> float:
    peak = path[0]
    worst = 0.0
    for value in path:
        peak = max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1.0)
    return float(worst)


def _spark(equity: pd.Series, points: int = 48) -> list[float]:
    values = equity.to_numpy(dtype="float64")
    if len(values) <= points:
        return [float(value) for value in values]
    slots = [
        int(round(i * (len(values) - 1) / (points - 1))) for i in range(points)
    ]
    return [float(values[slot]) for slot in slots]
