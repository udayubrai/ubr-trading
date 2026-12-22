"""Market-data layer: daily OHLCV + fundamentals from Yahoo Finance, cached per day."""
import hashlib
import json
import pickle
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pandas as pd
import yfinance as yf

CACHE = Path(__file__).parent / "cache"
CACHE.mkdir(exist_ok=True)


def _today() -> str:
    return date.today().isoformat()


def slot(live: bool = False) -> str:
    """Cache period for prices. A new one starts before the open, about every 3 hours in the session (every hour with
    live=True), at the close (15:31 IST) and at 16:15, so prices saved earlier in the day are never used after the close."""
    n = pd.Timestamp.now(tz="Asia/Kolkata")
    m = n.hour * 60 + n.minute
    part = "z" if m >= 975 else "y" if m >= 931 else "a" if m < 555 else f"m{n.hour if live else n.hour // 3}"
    return f"{n:%Y-%m-%d}{part}"


def get_prices(tickers: list[str], period: str = "3y", refresh: bool = False) -> dict[str, pd.DataFrame]:
    """Returns {ticker: OHLCV DataFrame}. Cached for the current slot()."""
    digest = hashlib.md5(",".join(sorted(tickers)).encode()).hexdigest()[:10]
    key = CACHE / f"prices_{slot()}_{period}_{digest}.pkl"
    if key.exists() and not refresh:
        return pickle.loads(key.read_bytes())

    raw = yf.download(tickers, period=period, interval="1d", group_by="ticker",
                      auto_adjust=True, progress=False, threads=True)
    out = {}
    for t in tickers:
        try:
            df = raw[t] if len(tickers) > 1 else raw
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(-1)
            df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
            if len(df) >= 150:
                out[t] = df
        except (KeyError, ValueError):
            continue
    key.write_bytes(pickle.dumps(out))
    return out


FUND_KEYS = {
    "marketCap": "MarketCap", "trailingPE": "PE", "forwardPE": "FwdPE",
    "priceToBook": "PB", "returnOnEquity": "ROE", "debtToEquity": "DebtEq",
    "revenueGrowth": "RevGrowth", "earningsGrowth": "EPSGrowth",
    "profitMargins": "NetMargin", "operatingMargins": "OpMargin",
    "currentRatio": "CurrentRatio", "heldPercentInsiders": "PromoterHold",
    "heldPercentInstitutions": "InstHold", "dividendYield": "DivYield",
    "pegRatio": "PEG", "freeCashflow": "FCF", "longName": "Name",
}


def _fetch_info(t: str) -> dict:
    try:
        info = yf.Ticker(t).info or {}
    except Exception:
        info = {}
    return {v: info.get(k) for k, v in FUND_KEYS.items()}


def get_fundamentals(tickers: list[str], refresh: bool = False) -> pd.DataFrame:
    key = CACHE / f"fund_{_today()}.json"
    cached = json.loads(key.read_text()) if key.exists() and not refresh else {}
    missing = [t for t in tickers if t not in cached]
    if missing:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for t, info in zip(missing, ex.map(_fetch_info, missing)):
                cached[t] = info
        key.write_text(json.dumps(cached))
    return pd.DataFrame({t: cached[t] for t in tickers}).T



def get_hourly(tickers: list[str], period: str = "6mo", refresh: bool = False) -> dict[str, pd.DataFrame]:
    """60-minute OHLCV (Yahoo keeps ~2 years of hourly bars). Cached for the current day."""
    tickers = sorted(set(tickers))
    if not tickers:
        return {}
    digest = hashlib.md5(",".join(tickers).encode()).hexdigest()[:10]
    key = CACHE / f"hourly_{slot(True)}_{period}_{digest}.pkl"
    if key.exists() and not refresh:
        return pickle.loads(key.read_bytes())
    out = {}
    try:
        raw = yf.download(tickers, period=period, interval="60m", group_by="ticker", auto_adjust=True,
                          progress=False, threads=True)
    except Exception:
        return out
    for t in tickers:
        try:
            df = raw[t] if len(tickers) > 1 else raw
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(-1)
            df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
            if len(df):
                out[t] = df
        except (KeyError, ValueError):
            continue
    key.write_bytes(pickle.dumps(out))
    return out
