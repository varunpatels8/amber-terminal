# AMBER

A personal market terminal: black screen, amber text, a command line across the top, and panels for world markets, charts, news, and backtests. Data comes from the [OpenBB Platform](https://github.com/OpenBB-finance/OpenBB). The interface is [Textual](https://github.com/Textualize/textual). Neither project is vendored here; both are pip dependencies.

OpenBB 5 dropped the built-in Yahoo Finance provider, so this app pins **OpenBB 4.4.3**, the release that still serves Yahoo through `obb.equity` with no API key. Python 3.10, 3.11, or 3.12.

![World markets](screenshots/world-markets.png)

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`requirements.txt` installs the pinned libraries and this package, which provides the `textual` command used below.

Optional environment variables:

| Variable | Used for |
| --- | --- |
| `FRED_API_KEY` | FRED series (unemployment, 10-year breakeven). The rates panel still shows Fed yields and the effective fed funds rate without it. |
| `SEC_USER_AGENT` | Contact string sent to EDGAR, for example `Ada Lovelace ada@example.com`. A default is set if this is empty. |
| `AMBER_PASSWORD` | Required to listen on a public address. HTTP Basic password. The username can be anything. |

## Run

In a terminal:

```bash
python -m terminal
```

In a browser, including a phone on the same network:

```bash
textual serve "python -m terminal"
```

That listens on `127.0.0.1:8000` and does not ask for a password. Binding a public address requires `AMBER_PASSWORD`; otherwise the process exits instead of serving open:

```bash
export AMBER_PASSWORD='choose-a-password'
textual serve --host 0.0.0.0 --port 8000 "python -m terminal"
```

Safari prompts for a username and password. The username is ignored. The password is `AMBER_PASSWORD`. The same check covers the page and the websocket upgrade.

Under about 80 columns (an iPhone through textual-serve is about 40) the four panels stack and one is visible at a time. The command line stays on top. Buttons under it — WEI, GP, N, BT, DES — switch panels and run that command for the ticker in the box, or NVDA if the box is empty. A wide terminal keeps the 2×2 grid and hides the buttons.

![Phone world board](screenshots/mobile-world.png)
![Phone NVDA chart](screenshots/mobile-nvda-gp.png)
![Phone NVDA backtest](screenshots/mobile-nvda-bt.png)

Type into the amber command line and press Enter. Up and Down walk previous commands. F1 opens the same help as `HELP`.

## Render

`render.yaml` is a Docker web service on the free plan. It runs `python -m terminal.serve`, which binds `0.0.0.0:$PORT` and builds websocket URLs from `RENDER_EXTERNAL_URL` (`wss://` when that origin is `https://`). Set `AMBER_PASSWORD` in the dashboard (`sync: false` in the blueprint). If it is empty, the container exits. `/healthz` is the only unauthenticated route, so Render's probe can succeed.

OpenBB plus vectorbt is a large process. On a 512MB instance the import alone can sit near the limit, and the first backtest compiles numba on top of that. If the free instance is killed, move the service to a plan with more RAM.

Render Blueprints clone from GitHub or GitLab. This repository is a private Origin draft, so Render cannot pull it until the code is on a Git host connected to the Render account, or the image is pushed to a registry Render can pull.

## Commands

| Command | What it does |
| --- | --- |
| `NVDA GP` | Daily candlesticks with the 50- and 200-day simple moving averages. `HP` is the same chart. |
| `NVDA DES` | Last price, profile, and recent SEC EDGAR filings. |
| `NVDA N` | Headlines for that ticker. |
| `N` | Broad market headlines. |
| `WEI` | Refresh the world board (indices, FX, rates, commodities, crypto). |
| `NVDA BT` | 50/200 SMA crossover against buy and hold, about 10 years of daily bars. |
| `NVDA BT 20 100` | Same backtest with a fast window of 20 and a slow window of 100. |
| `HELP` | Command list. |
| `Q` | Quit. |

`GP NVDA` is accepted as well as `NVDA GP`. A bad ticker or a dead feed prints in the panel that was asked for; the rest of the terminal stays up.

Crypto bases (`BTC`, `ETH`, `SOL`, …) use ccxt. The client tries Binance, then Kraken, then Coinbase, because Binance answers `451` from some US networks. The world-panel footer names the venue that answered.

## Backtest

`NVDA BT` runs a long-only 50/200 SMA crossover in [vectorbt](https://github.com/polakowo/vectorbt) and a buy-and-hold on the same bars.

* The cross is computed from closes. Yesterday's averages are compared with today's, so the signal exists only after the close.
* The order fills on the **next** bar's open. Signals are shifted forward one bar and vectorbt executes at the open of the bar where the shifted signal sits.
* Every fill pays **0.1%** fee and **0.1%** slippage. Slippage buys higher and sells lower.
* The path is then cut in two. The first **70%** of bars are in-sample. The last **30%** are out-of-sample. The windows are not used to pick the moving-average lengths.
* Out-of-sample is the number to trust. It is the bold column in the backtest panel, and the status line repeats it.

Buy and hold buys the first open, with the same fee and slippage, and never sells. Prices from Yahoo are split- and dividend-adjusted. A name with less than about ten years of history is labeled as such.

![NVDA daily chart](screenshots/nvda-gp.png)

![NVDA backtest](screenshots/nvda-bt.png)

![NVDA description and filings](screenshots/nvda-des.png)

## Data

| Panel | Source | Key |
| --- | --- | --- |
| Equities, indices, FX, commodities, news, profiles | Yahoo Finance through OpenBB (`provider="yfinance"`) | none |
| US Treasury yields, effective fed funds | OpenBB Federal Reserve provider | none |
| ECB reference rates (EURUSD, EURJPY, EURGBP) | OpenBB ECB provider | none |
| Unemployment, 10-year breakeven | FRED through OpenBB | `FRED_API_KEY` |
| SEC filings | EDGAR through OpenBB, with a User-Agent | none |
| Spot crypto | ccxt: Binance, else Kraken, else Coinbase | none |
| US gold reserves, when the IMF host answers | OpenBB IMF provider | none |

Responses sit in a short in-memory cache (quotes about 45 seconds, daily history about 10 minutes, filings about 30 minutes) so a refresh does not hammer the feeds.

## Tests

```bash
pytest
```

`tests/test_commands.py` covers the command grammar. `tests/test_backtest.py` checks next-bar fills, the 0.1% fee, slippage against the trader, a signal on the final bar that must not fill, and the 70/30 split (the two window returns compound to the full-path return, and only the out-of-sample window is marked as the one to trust).

Screenshots in `screenshots/` are Textual's own SVG export of a headless run against live data (`python -m terminal.capture`), plus PNG copies for this page.
