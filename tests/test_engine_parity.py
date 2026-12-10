"""The light engine used on small hosts must match vectorbt fill for fill."""

import numpy as np
import pandas as pd
import pytest

from terminal.backtest import engine


def _bars(seed: int, n: int = 1500) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, n)))
    open_ = close * (1 + rng.normal(0, 0.004, n))
    index = pd.bdate_range("2018-01-01", periods=n)
    return pd.DataFrame(
        {"open": open_, "high": np.maximum(open_, close) * 1.01,
         "low": np.minimum(open_, close) * 0.99, "close": close},
        index=index,
    )


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_light_engine_matches_vectorbt(seed, monkeypatch):
    pytest.importorskip("vectorbt")
    frame = _bars(seed)
    monkeypatch.setenv("AMBER_ENGINE", "vectorbt")
    reference = engine.run_backtest(frame)
    monkeypatch.setenv("AMBER_ENGINE", "light")
    light = engine.run_backtest(frame)
    assert len(light.strategy_fills) == len(reference.strategy_fills) > 0
    for a, b in zip(light.strategy_fills, reference.strategy_fills):
        assert a.side == b.side
        assert a.price == pytest.approx(b.price, rel=1e-9)
        assert a.size == pytest.approx(b.size, rel=1e-9)
        assert a.fees == pytest.approx(b.fees, rel=1e-9)
    assert light.strategy_total_return == pytest.approx(reference.strategy_total_return, rel=1e-9)
    assert light.hold_total_return == pytest.approx(reference.hold_total_return, rel=1e-9)
    assert light.strategy_oos.sharpe == pytest.approx(reference.strategy_oos.sharpe, rel=1e-9)
