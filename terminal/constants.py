"""Shared defaults for commands, charts, and the backtest."""

FAST_WINDOW = 50
SLOW_WINDOW = 200
FEE_RATE = 0.001  # 0.1% of notional, charged on every fill
SLIPPAGE_RATE = 0.001  # 0.1% against the fill: buys up, sells down
IS_FRACTION = 0.70
INIT_CASH = 100_000.0
CHART_YEARS = 3
BACKTEST_YEARS = 10

# SEC EDGAR rejects generic clients. Override with SEC_USER_AGENT
# ("Name email@domain") so filings are fetched under your own contact.
DEFAULT_SEC_USER_AGENT = (
    "AmberTerminal/1.0 (personal research terminal; research@amber-terminal.local)"
)
