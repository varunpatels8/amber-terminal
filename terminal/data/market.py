"""Free market data.

Stocks, indices, FX, and commodities come from Yahoo Finance through the
OpenBB Platform (no key). Macro series come from FRED when ``FRED_API_KEY``
is set, and the rates panel still works from the Federal Reserve, ECB, and
OECD providers when it is not. SEC filings go through OpenBB's EDGAR
connector with an explicit User-Agent. Crypto quotes and history come from
ccxt, trying Binance and falling back to Kraken and Coinbase.
"""

from __future__ import annotations

import contextlib
import io
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from threading import Lock, RLock
from typing import Any

import pandas as pd

from terminal.constants import DEFAULT_SEC_USER_AGENT
from terminal.data.cache import CACHE

_API = RLock()
_IMPORT = Lock()
_OBB: Any = None
_WARMED = False
_CRYPTO_VENUE: str | None = None

_QUOTE_TTL = 45
_HISTORY_TTL = 600
_NEWS_TTL = 180
_FILING_TTL = 1800
_POLICY_TTL = 900

_CRYPTO = {
    "BTC",
    "ETH",
    "SOL",
    "XRP",
    "DOGE",
    "ADA",
    "AVAX",
    "DOT",
    "LINK",
    "LTC",
    "BCH",
    "BNB",
}
_ALIASES = {
    "SPX": "^GSPC",
    "SP500": "^GSPC",
    "NDX": "^NDX",
    "DJI": "^DJI",
    "DOW": "^DJI",
    "VIX": "^VIX",
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "OIL": "CL=F",
    "WTI": "CL=F",
    "BRENT": "BZ=F",
    "NATGAS": "NG=F",
    "COPPER": "HG=F",
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "USDJPY=X",
}
_VENUES = ("binance", "kraken", "coinbase")
_QUOTES = {
    "binance": ("USDT", "USD"),
    "kraken": ("USDT", "USD"),
    "coinbase": ("USD", "USDT"),
}

# (group, label, yahoo symbol)
_BOARD = [
    ("EQUITIES", "SPX", "^GSPC"),
    ("EQUITIES", "DJI", "^DJI"),
    ("EQUITIES", "COMP", "^IXIC"),
    ("EQUITIES", "FTSE", "^FTSE"),
    ("EQUITIES", "DAX", "^GDAXI"),
    ("EQUITIES", "NKY", "^N225"),
    ("EQUITIES", "HSI", "^HSI"),
    ("FX", "EURUSD", "EURUSD=X"),
    ("FX", "GBPUSD", "GBPUSD=X"),
    ("FX", "USDJPY", "USDJPY=X"),
    ("FX", "USDCHF", "USDCHF=X"),
    ("COMMODITIES", "GOLD", "GC=F"),
    ("COMMODITIES", "WTI", "CL=F"),
    ("COMMODITIES", "COPPER", "HG=F"),
]
_GROUP_ORDER = {
    "EQUITIES": 0,
    "RATES": 1,
    "FX": 2,
    "CRYPTO": 3,
    "COMMODITIES": 4,
    "ECB FX": 5,
    "POLICY": 6,
    "FRED": 6,
    "IMF": 7,
}
_CRYPTO_BOARD = ("BTC", "ETH", "SOL")


class DataError(RuntimeError):
    """A data request failed in a way the panel can show."""


@dataclass(frozen=True)
class Quote:
    """One row on the world board."""

    group: str
    label: str
    last: float | None = None
    change: float | None = None
    kind: str = "price"  # price, yield, note
    note: str = ""


@dataclass(frozen=True)
class WorldSnapshot:
    """Everything the world-markets panel needs."""

    quotes: tuple[Quote, ...]
    footer: str


@dataclass(frozen=True)
class NewsItem:
    """One headline."""

    published: datetime | None
    title: str
    source: str
    summary: str


@dataclass(frozen=True)
class Filing:
    """One SEC filing row."""

    filed: str
    form: str
    description: str


@dataclass(frozen=True)
class Description:
    """Quote, profile, and recent filings for DES."""

    ticker: str
    name: str
    exchange: str
    last: float | None
    prev_close: float | None
    open: float | None
    high: float | None
    low: float | None
    volume: float | None
    market_cap: float | None
    sector: str
    industry: str
    summary: str
    beta: float | None
    employees: str
    currency: str
    sma50: float | None
    sma200: float | None
    filings: tuple[Filing, ...]
    notes: tuple[str, ...]


def warm() -> None:
    """Import OpenBB and set the SEC User-Agent before the TUI takes the screen."""
    global _WARMED
    if _WARMED:
        return
    _client()
    _WARMED = True


def clean_error(exc: BaseException) -> str:
    """Short, single-line message safe to put in a panel."""
    text = str(exc).strip() or exc.__class__.__name__
    for prefix in ("[Unexpected Error] ->", "[Error] ->"):
        text = text.replace(prefix, "")
    text = " ".join(text.split())
    if len(text) > 280:
        text = text[:277] + "…"
    return text or exc.__class__.__name__


def classify(symbol: str) -> tuple[str, str]:
    """Return ``("crypto", base)`` or ``("yahoo", yahoo_symbol)``."""
    token = symbol.strip().upper()
    token = _ALIASES.get(token, token)
    base = _crypto_base(token)
    if base:
        return "crypto", base
    return "yahoo", token


def get_history(symbol: str, years: int) -> pd.DataFrame:
    """Daily OHLC for a stock, index, FX pair, future, or crypto base."""
    kind, name = classify(symbol)
    key = f"hist:{kind}:{name}:{years}"
    cached = CACHE.get(key)
    if isinstance(cached, pd.DataFrame):
        return cached
    with _API:
        cached = CACHE.get(key)
        if isinstance(cached, pd.DataFrame):
            return cached
        frame = _crypto_history(name, years) if kind == "crypto" else _yahoo_history(name, years)
        CACHE.set(key, frame, _HISTORY_TTL)
        return frame.copy()


def load_world(force: bool = False) -> WorldSnapshot:
    """Indices, FX, commodities, crypto, and central-bank rates."""
    key = "world"
    if force:
        CACHE.delete(key)
        CACHE.delete("policy")
    cached = CACHE.get(key)
    if isinstance(cached, WorldSnapshot):
        return cached
    quotes: list[Quote] = []
    notes: list[str] = []
    try:
        quotes.extend(_yahoo_board())
    except Exception as exc:  # noqa: BLE001 - panel must survive a dead feed
        notes.append(f"Yahoo {clean_error(exc)}")
        quotes.append(Quote("EQUITIES", "Yahoo", kind="note", note="unavailable"))
    venue = None
    try:
        crypto, venue = _crypto_board()
        quotes.extend(crypto)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Crypto {clean_error(exc)}")
        quotes.append(Quote("CRYPTO", "Crypto", kind="note", note="unavailable"))
    try:
        quotes.extend(_policy())
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Rates {clean_error(exc)}")
    fred = "on" if os.environ.get("FRED_API_KEY", "").strip() else "off"
    venue_name = venue.capitalize() if venue else "down"
    quotes.sort(key=lambda row: _GROUP_ORDER.get(row.group, 9))
    footer = f"OpenBB · {venue_name} · FRED {fred}"
    if notes:
        footer += "  ·  " + "; ".join(notes)[:120]
    snapshot = WorldSnapshot(tuple(quotes), footer)
    CACHE.set(key, snapshot, _QUOTE_TTL)
    return snapshot


def load_news(symbol: str | None) -> tuple[str, tuple[NewsItem, ...]]:
    """Company headlines, or SPY headlines when no ticker is given."""
    target = (symbol or "SPY").strip().upper()
    title = "HEADLINES" if symbol is None else f"NEWS  {target}"
    kind, name = classify(target)
    yahoo_symbol = f"{name}-USD" if kind == "crypto" else name
    key = f"news:{yahoo_symbol}"
    cached = CACHE.get(key)
    if isinstance(cached, tuple):
        return title, tuple(cached)
    with _API:
        cached = CACHE.get(key)
        if isinstance(cached, tuple):
            return title, tuple(cached)
        frame = _to_frame(
            _client().news.company(yahoo_symbol, provider="yfinance", limit=12)
        )
        items = _news_items(frame)
        if not items:
            raise DataError(f"No headlines for {target}.")
        CACHE.set(key, items, _NEWS_TTL)
        return title, tuple(items)


def load_description(symbol: str) -> Description:
    """Quote, profile, and recent EDGAR filings for DES."""
    kind, name = classify(symbol)
    if kind == "crypto":
        return _crypto_description(name)
    notes: list[str] = []
    quote = _quote_row(name)
    profile: dict[str, Any] = {}
    try:
        profile = _first_row(
            _to_frame(_client_call(lambda obb: obb.equity.profile(name, provider="yfinance")))
        )
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Profile: {clean_error(exc)}")
    filings: list[Filing] = []
    try:
        filings = _filings(name)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"SEC filings: {clean_error(exc)}")
    history = None
    try:
        history = get_history(name, 2)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"History: {clean_error(exc)}")
    last = _num(quote.get("last_price"))
    prev = _num(quote.get("prev_close"))
    if last is None and history is not None and not history.empty:
        last = float(history["close"].iloc[-1])
        if len(history) > 1:
            prev = float(history["close"].iloc[-2])
    sma50 = None
    sma200 = None
    if history is not None and len(history) >= 50:
        sma50 = float(history["close"].rolling(50).mean().iloc[-1])
    if history is not None and len(history) >= 200:
        sma200 = float(history["close"].rolling(200).mean().iloc[-1])
    if sma50 is None:
        sma50 = _num(quote.get("ma_50d"))
    if sma200 is None:
        sma200 = _num(quote.get("ma_200d"))
    summary = str(profile.get("long_description") or profile.get("short_description") or "")
    summary = " ".join(summary.split())
    if len(summary) > 480:
        summary = summary[:477].rsplit(" ", 1)[0] + "…"
    employees = profile.get("employees")
    return Description(
        ticker=name,
        name=str(quote.get("name") or profile.get("name") or name),
        exchange=str(quote.get("exchange") or profile.get("stock_exchange") or ""),
        last=last,
        prev_close=prev,
        open=_num(quote.get("open")),
        high=_num(quote.get("high")),
        low=_num(quote.get("low")),
        volume=_num(quote.get("volume")),
        market_cap=_num(profile.get("market_cap")),
        sector=str(profile.get("sector") or ""),
        industry=str(profile.get("industry_category") or profile.get("industry") or ""),
        summary=summary,
        beta=_num(profile.get("beta")),
        employees="" if employees in (None, "") else f"{int(float(employees)):,}",
        currency=str(quote.get("currency") or profile.get("currency") or "USD"),
        sma50=sma50,
        sma200=sma200,
        filings=tuple(filings),
        notes=tuple(notes),
    )


def _client() -> Any:
    global _OBB
    if _OBB is not None:
        return _OBB
    # One thread imports OpenBB; concurrent workers wait instead of importing in parallel.
    with _IMPORT:
        if _OBB is not None:
            return _OBB
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            from openbb import obb
            from openbb_sec.utils import definitions as sec_defs

            agent = os.environ.get("SEC_USER_AGENT", DEFAULT_SEC_USER_AGENT).strip()
            sec_defs.HEADERS["User-Agent"] = agent
            sec_defs.SEC_HEADERS["User-Agent"] = agent
            _apply_fred(obb)
            _OBB = obb
    return _OBB


def _apply_fred(obb: Any) -> None:
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key:
        return
    with contextlib.suppress(Exception):
        obb.user.credentials.fred_api_key = key


def _client_call(fn):
    with _API:
        obb = _client()
        _apply_fred(obb)
        return fn(obb)


def _to_frame(result: Any) -> pd.DataFrame:
    if result is None:
        return pd.DataFrame()
    for method in ("to_df", "to_dataframe"):
        if hasattr(result, method):
            frame = getattr(result, method)()
            if isinstance(frame, pd.DataFrame):
                return frame
    rows = getattr(result, "results", None)
    if rows:
        dumped = []
        for row in rows:
            if hasattr(row, "model_dump"):
                dumped.append(row.model_dump())
            elif isinstance(row, dict):
                dumped.append(row)
        if dumped:
            return pd.DataFrame(dumped)
    return pd.DataFrame()


def _yahoo_history(symbol: str, years: int) -> pd.DataFrame:
    start = (date.today() - timedelta(days=int(365.25 * years) + 14)).isoformat()

    def _pull(adjustment: str | None) -> pd.DataFrame:
        def _call(obb):
            kwargs = {
                "symbol": symbol,
                "start_date": start,
                "interval": "1d",
                "provider": "yfinance",
            }
            if adjustment:
                kwargs["adjustment"] = adjustment
            return obb.equity.price.historical(**kwargs)

        return _normalize_ohlc(_to_frame(_client_call(_call)), symbol)

    try:
        frame = _pull("splits_and_dividends")
    except Exception:
        frame = _pull(None)
    if frame.empty and symbol.startswith("^"):
        def _index(obb):
            return obb.index.price.historical(
                symbol, start_date=start, interval="1d", provider="yfinance"
            )

        frame = _normalize_ohlc(_to_frame(_client_call(_index)), symbol)
    if len(frame) < 5:
        raise DataError(f"No daily prices for {symbol}. Check the ticker.")
    return frame


def _normalize_ohlc(frame: pd.DataFrame, symbol: str | None = None) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    out = frame.copy()
    out.columns = [str(column).lower() for column in out.columns]
    if "symbol" in out.columns and symbol:
        mask = out["symbol"].astype(str).str.upper() == symbol.upper()
        if mask.any():
            out = out.loc[mask]
    if "date" in out.columns:
        out = out.set_index("date")
    out.index = pd.to_datetime(out.index, utc=True).tz_convert(None)
    out = out.sort_index()
    out = out[~out.index.duplicated(keep="last")]
    for column in ("open", "high", "low", "close"):
        if column not in out.columns:
            raise DataError(f"Price history for {symbol or 'symbol'} has no {column}.")
    if "volume" not in out.columns:
        out["volume"] = 0.0
    out = out[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
    return out.dropna(subset=["open", "high", "low", "close"])


def _yahoo_board() -> list[Quote]:
    symbols = [symbol for _, _, symbol in _BOARD]
    start = (date.today() - timedelta(days=18)).isoformat()

    def _call(obb):
        return obb.equity.price.historical(
            symbols, start_date=start, interval="1d", provider="yfinance"
        )

    frame = _to_frame(_client_call(_call))
    if frame.empty:
        raise DataError("Yahoo returned no index or FX quotes.")
    frame = frame.copy()
    frame.columns = [str(column).lower() for column in frame.columns]
    if "date" in frame.columns:
        frame = frame.set_index("date")
    frame.index = pd.to_datetime(frame.index, utc=True).tz_convert(None)
    changes: dict[str, tuple[float, float | None]] = {}
    if "symbol" not in frame.columns:
        raise DataError("Yahoo quote batch had no symbols.")
    for symbol, group in frame.groupby(frame["symbol"].astype(str).str.upper()):
        group = group.sort_index()
        closes = pd.to_numeric(group["close"], errors="coerce").dropna()
        if closes.empty:
            continue
        last = float(closes.iloc[-1])
        prev = float(closes.iloc[-2]) if len(closes) > 1 else None
        change = (last / prev - 1.0) if prev else None
        changes[str(symbol)] = (last, change)
    quotes: list[Quote] = []
    seen: set[str] = set()
    for group, label, symbol in _BOARD:
        if group not in seen:
            seen.add(group)
        hit = changes.get(symbol.upper())
        if hit is None:
            continue
        quotes.append(Quote(group, label, hit[0], hit[1], "price"))
    if not quotes:
        raise DataError("Yahoo returned no usable closes.")
    return quotes


def _policy() -> list[Quote]:
    key = "policy"
    cached = CACHE.get(key)
    if isinstance(cached, list):
        return list(cached)
    rows: list[Quote] = []
    rows.extend(_fed_yields())
    rows.extend(_oecd_rates())
    rows.extend(_ecb_fx())
    rows.extend(_fred_macro())
    rows.extend(_imf_gold())
    if not any(row.kind == "note" and row.label == "FRED" for row in rows):
        if not os.environ.get("FRED_API_KEY", "").strip():
            rows.append(Quote("POLICY", "FRED", kind="note", note="set FRED_API_KEY"))
    CACHE.set(key, rows, _POLICY_TTL)
    return list(rows)


def _fed_yields() -> list[Quote]:
    rows: list[Quote] = []
    try:
        frame = _to_frame(
            _client_call(
                lambda obb: obb.fixedincome.government.treasury_rates(
                    provider="federal_reserve"
                )
            )
        )
        frame = _dated(frame)
        columns = {"year_2": "US2Y", "year_10": "US10Y", "year_30": "US30Y"}
        for column, label in columns.items():
            if column not in frame.columns:
                continue
            series = pd.to_numeric(frame[column], errors="coerce").dropna()
            if series.empty:
                continue
            last = float(series.iloc[-1])
            prev = float(series.iloc[-2]) if len(series) > 1 else None
            change = (last - prev) if prev is not None else None
            rows.append(Quote("RATES", label, last, change, "yield"))
    except Exception:  # noqa: BLE001
        rows.append(Quote("RATES", "UST", kind="note", note="Fed feed down"))
    try:
        frame = _dated(
            _to_frame(
                _client_call(lambda obb: obb.fixedincome.rate.effr(provider="federal_reserve"))
            )
        )
        if "rate" in frame.columns:
            series = pd.to_numeric(frame["rate"], errors="coerce").dropna()
            if not series.empty:
                last = float(series.iloc[-1])
                prev = float(series.iloc[-2]) if len(series) > 1 else None
                rows.append(
                    Quote(
                        "RATES",
                        "EFFR",
                        last,
                        (last - prev) if prev is not None else None,
                        "yield",
                    )
                )
    except Exception:  # noqa: BLE001
        pass
    return rows


def _oecd_rates() -> list[Quote]:
    rows: list[Quote] = []
    specs = (("immediate", "EA ON"), ("long", "EA 10Y"))
    for duration, label in specs:
        try:
            frame = _dated(
                _to_frame(
                    _client_call(
                        lambda obb, duration=duration: obb.economy.interest_rates(
                            country="euro_area19",
                            duration=duration,
                            provider="oecd",
                        )
                    )
                )
            )
            number = frame.select_dtypes("number")
            if number.empty:
                continue
            series = number.iloc[:, 0].dropna()
            if series.empty:
                continue
            last = float(series.iloc[-1])
            prev = float(series.iloc[-2]) if len(series) > 1 else None
            rows.append(
                Quote(
                    "RATES",
                    label,
                    last,
                    (last - prev) if prev is not None else None,
                    "yield",
                )
            )
        except Exception:  # noqa: BLE001
            continue
    return rows


def _ecb_fx() -> list[Quote]:
    try:
        frame = _to_frame(
            _client_call(lambda obb: obb.currency.reference_rates(provider="ecb"))
        )
    except Exception:  # noqa: BLE001
        return []
    if frame.shape[1] < 2:
        return []
    label_col, value_col = frame.columns[0], frame.columns[1]
    mapping: dict[str, float] = {}
    for _, row in frame.iterrows():
        key = str(row[label_col]).upper()
        try:
            mapping[key] = float(row[value_col])
        except (TypeError, ValueError):
            continue
    wanted = (("USD", "EURUSD"), ("JPY", "EURJPY"), ("GBP", "EURGBP"))
    rows = []
    for code, label in wanted:
        if code in mapping:
            rows.append(Quote("ECB FX", label, mapping[code], None, "price"))
    return rows


def _fred_macro() -> list[Quote]:
    if not os.environ.get("FRED_API_KEY", "").strip():
        return []
    rows: list[Quote] = []
    specs = (("UNRATE", "UNRATE"), ("T10YIE", "10Y BE"))
    for series_id, label in specs:
        try:
            frame = _dated(
                _to_frame(
                    _client_call(
                        lambda obb, series_id=series_id: obb.economy.fred_series(
                            series_id, provider="fred"
                        )
                    )
                )
            )
            number = frame.select_dtypes("number")
            if number.empty:
                continue
            series = number.iloc[:, 0].dropna()
            if series.empty:
                continue
            last = float(series.iloc[-1])
            prev = float(series.iloc[-2]) if len(series) > 1 else None
            # FRED publishes these in percent, not as a fraction.
            rows.append(
                Quote(
                    "FRED",
                    label,
                    last / 100.0,
                    ((last - prev) / 100.0) if prev is not None else None,
                    "yield",
                )
            )
        except Exception as exc:  # noqa: BLE001
            rows.append(Quote("FRED", label, kind="note", note=clean_error(exc)[:40]))
    return rows


def _imf_gold() -> list[Quote]:
    try:
        frame = _dated(
            _to_frame(
                _client_call(
                    lambda obb: obb.economy.indicators(
                        symbol="gold_reserves",
                        country="united_states",
                        provider="imf",
                        frequency="annual",
                    )
                )
            )
        )
        number = frame.select_dtypes("number")
        if number.empty:
            return []
        series = number.iloc[:, 0].dropna()
        if series.empty:
            return []
        return [Quote("IMF", "US GOLD", float(series.iloc[-1]), None, "price")]
    except Exception:  # noqa: BLE001
        return []


def _dated(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    out = frame.copy()
    out.columns = [str(column).lower() for column in out.columns]
    if "date" in out.columns:
        out = out.set_index("date")
    out.index = pd.to_datetime(out.index, utc=True, errors="coerce").tz_convert(None)
    return out.sort_index()


def _crypto_board() -> tuple[list[Quote], str]:
    quotes: list[Quote] = []
    venue = None
    for base in _CRYPTO_BOARD:
        ticker, used, _symbol = _crypto_ticker(base)
        venue = used
        last = ticker.get("last")
        percentage = ticker.get("percentage")
        change = None
        if percentage is not None:
            change = float(percentage) / 100.0
        elif last and ticker.get("open"):
            change = float(last) / float(ticker["open"]) - 1.0
        quotes.append(
            Quote("CRYPTO", base, float(last) if last is not None else None, change, "price")
        )
    if venue is None:
        raise DataError("No crypto venue returned a ticker.")
    return quotes, venue


def _crypto_description(base: str) -> Description:
    ticker, venue, symbol = _crypto_ticker(base)
    last = ticker.get("last")
    open_ = ticker.get("open")
    high = ticker.get("high")
    low = ticker.get("low")
    prev = ticker.get("previousClose") or open_
    change_note = f"{venue} {symbol}"
    return Description(
        ticker=base,
        name=f"{base} ({symbol})",
        exchange=venue,
        last=float(last) if last is not None else None,
        prev_close=float(prev) if prev else None,
        open=float(open_) if open_ else None,
        high=float(high) if high else None,
        low=float(low) if low else None,
        volume=_num(ticker.get("baseVolume")),
        market_cap=None,
        sector="Crypto",
        industry=change_note,
        summary=f"Spot {symbol} from {venue} via ccxt. No API key.",
        beta=None,
        employees="",
        currency=symbol.split("/")[-1],
        sma50=None,
        sma200=None,
        filings=(),
        notes=("SEC filings apply to listed companies, not spot crypto.",),
    )


def _crypto_history(base: str, years: int) -> pd.DataFrame:
    venue, symbol, exchange = _crypto_exchange(base)
    since = int(
        (datetime.now(timezone.utc) - timedelta(days=int(365.25 * years) + 5)).timestamp()
        * 1000
    )
    rows: list[list[float]] = []
    seen: set[int] = set()
    while len(rows) < 5000:
        batch = exchange.fetch_ohlcv(symbol, timeframe="1d", since=since, limit=1000)
        if not batch:
            break
        added = 0
        for row in batch:
            stamp = int(row[0])
            if stamp in seen:
                continue
            seen.add(stamp)
            rows.append(row)
            added += 1
        if added == 0:
            break
        next_since = int(batch[-1][0]) + 1
        if next_since <= since:
            break
        since = next_since
        if len(batch) < 1000:
            break
    if len(rows) < 5:
        raise DataError(f"No daily candles for {base} on {venue}.")
    frame = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    frame.index = pd.to_datetime(frame["ts"], unit="ms", utc=True).dt.tz_convert(None)
    frame = frame.drop(columns=["ts"]).sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    return frame[["open", "high", "low", "close", "volume"]].astype(float)


def _crypto_ticker(base: str) -> tuple[dict, str, str]:
    exchange, venue, symbol = _crypto_exchange(base)
    ticker = exchange.fetch_ticker(symbol)
    return ticker, venue, symbol


def _crypto_exchange(base: str):
    global _CRYPTO_VENUE
    import ccxt

    order = list(_VENUES)
    if _CRYPTO_VENUE in order:
        order.remove(_CRYPTO_VENUE)
        order.insert(0, _CRYPTO_VENUE)
    errors: list[str] = []
    for venue in order:
        try:
            exchange = getattr(ccxt, venue)({"timeout": 15000, "enableRateLimit": True})
            symbol = _crypto_symbol(exchange, venue, base)
            _CRYPTO_VENUE = venue
            return exchange, venue, symbol
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{venue}: {clean_error(exc)}")
    raise DataError("Crypto venues failed. " + " | ".join(errors)[:240])


def _crypto_symbol(exchange, venue: str, base: str) -> str:
    for quote in _QUOTES.get(venue, ("USDT", "USD")):
        symbol = f"{base}/{quote}"
        try:
            exchange.fetch_ticker(symbol)
            return symbol
        except Exception:
            continue
    markets = exchange.load_markets()
    for quote in ("USDT", "USD", "USDC"):
        symbol = f"{base}/{quote}"
        if symbol in markets:
            return symbol
    raise DataError(f"{base} is not listed")


def _crypto_base(token: str) -> str | None:
    if token in _CRYPTO:
        return token
    for suffix in ("-USDT", "-USD", "/USDT", "/USD"):
        if token.endswith(suffix):
            base = token[: -len(suffix)]
            if base in _CRYPTO:
                return base
    if token.endswith("USDT") and token[:-4] in _CRYPTO:
        return token[:-4]
    return None


def _quote_row(symbol: str) -> dict[str, Any]:
    frame = _to_frame(
        _client_call(lambda obb: obb.equity.price.quote(symbol, provider="yfinance"))
    )
    return _first_row(frame)


def _first_row(frame: pd.DataFrame) -> dict[str, Any]:
    if frame is None or frame.empty:
        return {}
    row = frame.iloc[0]
    return {str(key).lower(): value for key, value in row.items()}


def _filings(symbol: str) -> list[Filing]:
    key = f"filings:{symbol}"
    cached = CACHE.get(key)
    if isinstance(cached, list):
        return list(cached)
    frame = _to_frame(
        _client_call(
            lambda obb: obb.equity.fundamental.filings(
                symbol, provider="sec", limit=12
            )
        )
    )
    if frame.empty:
        raise DataError(f"No SEC filings for {symbol}.")
    frame = frame.copy()
    frame.columns = [str(column).lower() for column in frame.columns]
    if "filing_date" in frame.columns:
        frame = frame.sort_values("filing_date", ascending=False)
    filings: list[Filing] = []
    for _, row in frame.head(8).iterrows():
        filed = str(row.get("filing_date") or "")[:10]
        form = str(row.get("report_type") or "")
        description = str(row.get("primary_doc_description") or form)
        filings.append(Filing(filed, form, description))
    CACHE.set(key, filings, _FILING_TTL)
    return filings


def _news_items(frame: pd.DataFrame) -> list[NewsItem]:
    if frame is None or frame.empty:
        return []
    out = frame.copy()
    out.columns = [str(column).lower() for column in out.columns]
    items: list[NewsItem] = []
    for stamp, row in out.iterrows():
        published = None
        if "date" in out.columns and pd.notna(row.get("date")):
            published = pd.Timestamp(row["date"]).to_pydatetime()
        elif not isinstance(stamp, int):
            try:
                published = pd.Timestamp(stamp).to_pydatetime()
            except (ValueError, TypeError):
                published = None
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        source = str(row.get("source") or "Yahoo Finance")
        summary = str(row.get("summary") or row.get("excerpt") or "")
        summary = " ".join(summary.split())
        if len(summary) > 180:
            summary = summary[:177].rsplit(" ", 1)[0] + "…"
        items.append(NewsItem(published, title, source, summary))
    return items[:12]


def _num(value: Any) -> float | None:
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(number):
        return None
    return number
