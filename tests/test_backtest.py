"""Fees, next-bar fills, and the in-sample / out-of-sample split."""

import numpy as np
import pandas as pd
import pytest

from terminal.backtest.engine import BacktestError, run_backtest


def _golden(close: pd.Series, fast: int, slow: int) -> pd.Series:
    fast_ma = close.rolling(fast, min_periods=fast).mean()
    slow_ma = close.rolling(slow, min_periods=slow).mean()
    cross = (fast_ma > slow_ma) & (fast_ma.shift(1) <= slow_ma.shift(1))
    return cross.fillna(False)


def _step_prices() -> tuple[pd.DataFrame, int]:
    """Flat market, then a jump. The next open gaps down, away from the signal close."""
    index = pd.bdate_range("2020-01-01", periods=24)
    close = pd.Series([100.0] * 10 + [120.0] * 14, index=index)
    golden = _golden(close, fast=3, slow=8)
    crosses = np.flatnonzero(golden.to_numpy())
    assert len(crosses) >= 1
    signal = int(crosses[0])
    assert signal < len(index) - 1
    open_ = close.shift(1)
    open_.iloc[0] = 100.0
    open_.iloc[signal + 1] = 50.0
    high = pd.concat([open_, close], axis=1).max(axis=1)
    low = pd.concat([open_, close], axis=1).min(axis=1)
    frame = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close}, index=index
    )
    return frame, signal


def test_fill_is_next_bar_open_with_slippage_and_fee():
    frame, signal = _step_prices()
    result = run_backtest(frame, fast=3, slow=8, fees=0.001, slippage=0.001)
    buys = [fill for fill in result.strategy_fills if fill.side.lower() == "buy"]
    assert buys, "expected a long entry"
    buy = buys[0]
    assert pd.Timestamp(buy.timestamp) == frame.index[signal + 1]
    assert pd.Timestamp(buy.timestamp) != frame.index[signal]
    expected_px = 50.0 * 1.001
    assert buy.price == pytest.approx(expected_px, rel=1e-6)
    assert buy.price < 60  # not the signal bar's 120 close
    notional = buy.size * buy.price
    assert buy.fees == pytest.approx(notional * 0.001, rel=1e-6)
    assert buy.fees > 0


def test_zero_fees_and_slippage_fill_at_the_raw_open():
    frame, signal = _step_prices()
    result = run_backtest(frame, fast=3, slow=8, fees=0.0, slippage=0.0)
    buy = next(fill for fill in result.strategy_fills if fill.side.lower() == "buy")
    assert buy.price == pytest.approx(float(frame["open"].iloc[signal + 1]))
    assert buy.fees == 0.0


def test_slippage_worsens_the_buy():
    frame, _signal = _step_prices()
    slipped = run_backtest(frame, fast=3, slow=8, fees=0.0, slippage=0.001)
    raw = run_backtest(frame, fast=3, slow=8, fees=0.0, slippage=0.0)
    slipped_buy = next(fill for fill in slipped.strategy_fills if fill.side.lower() == "buy")
    raw_buy = next(fill for fill in raw.strategy_fills if fill.side.lower() == "buy")
    assert slipped_buy.price == pytest.approx(raw_buy.price * 1.001, rel=1e-6)


def test_signal_on_the_final_bar_does_not_fill():
    frame, signal = _step_prices()
    truncated = frame.iloc[: signal + 1]
    result = run_backtest(truncated, fast=3, slow=8, fees=0.001, slippage=0.001)
    buys = [fill for fill in result.strategy_fills if fill.side.lower() == "buy"]
    assert buys == []


def test_buy_and_hold_pays_the_same_friction_on_the_first_open():
    frame, _signal = _step_prices()
    result = run_backtest(frame, fast=3, slow=8, fees=0.001, slippage=0.001)
    assert len(result.hold_fills) == 1
    buy = result.hold_fills[0]
    assert buy.side.lower() == "buy"
    assert pd.Timestamp(buy.timestamp) == frame.index[0]
    assert buy.price == pytest.approx(float(frame["open"].iloc[0]) * 1.001, rel=1e-6)
    assert buy.fees == pytest.approx(buy.size * buy.price * 0.001, rel=1e-6)


def test_is_oos_split_is_seventy_thirty_and_compounds():
    index = pd.bdate_range("2016-01-01", periods=100)
    close = pd.Series(np.linspace(100.0, 180.0, 100), index=index)
    open_ = close.shift(1)
    open_.iloc[0] = close.iloc[0]
    high = pd.concat([open_, close], axis=1).max(axis=1) * 1.001
    low = pd.concat([open_, close], axis=1).min(axis=1) * 0.999
    frame = pd.DataFrame({"open": open_, "high": high, "low": low, "close": close})
    result = run_backtest(frame, fast=5, slow=15, fees=0.001, slippage=0.001)

    assert result.strategy_is.bars == 70
    assert result.strategy_oos.bars == 30
    assert result.hold_is.bars == 70
    assert result.hold_oos.bars == 30
    assert result.strategy_oos.trusted is True
    assert result.strategy_is.trusted is False
    assert result.hold_oos.trusted is True
    assert result.oos_start_fraction == pytest.approx(0.70)
    assert result.strategy_is.end < result.strategy_oos.start
    assert result.is_fraction == pytest.approx(0.70)

    compounded = (1 + result.strategy_is.total_return) * (
        1 + result.strategy_oos.total_return
    ) - 1
    assert compounded == pytest.approx(result.strategy_total_return, rel=1e-9, abs=1e-9)
    hold = (1 + result.hold_is.total_return) * (1 + result.hold_oos.total_return) - 1
    assert hold == pytest.approx(result.hold_total_return, rel=1e-9, abs=1e-9)
    # Friction on the opening buy makes buy-and-hold trail a frictionless rise,
    # but both windows still have a defined, finite result.
    assert np.isfinite(result.strategy_oos.sharpe)
    assert np.isfinite(result.strategy_oos.max_drawdown)
    assert result.strategy_oos.max_drawdown <= 0


def test_short_history_and_bad_windows_raise():
    index = pd.bdate_range("2024-01-01", periods=10)
    close = pd.Series(np.linspace(10, 11, 10), index=index)
    frame = pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close}
    )
    with pytest.raises(BacktestError):
        run_backtest(frame, fast=50, slow=200)
    with pytest.raises(BacktestError):
        run_backtest(frame, fast=20, slow=10)
