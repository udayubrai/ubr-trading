"""Technical indicators, implemented with pandas/numpy only (no TA-Lib needed)."""
import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def macd(close: pd.Series, f=12, s=26, sig=9):
    line = ema(close, f) - ema(close, s)
    signal = ema(line, sig)
    return line, signal, line - signal


def adx(df: pd.DataFrame, n: int = 14):
    h, l = df["High"], df["Low"]
    up, dn = h.diff(), -l.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean().fillna(0), plus_di, minus_di


def supertrend(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> pd.Series:
    """Returns +1 for uptrend, -1 for downtrend."""
    hl2 = (df["High"] + df["Low"]) / 2
    a = atr(df, n)
    upper, lower = (hl2 + mult * a).values, (hl2 - mult * a).values
    close = df["Close"].values
    fu, fl = upper.copy(), lower.copy()
    trend = np.ones(len(df))
    for i in range(1, len(df)):
        fu[i] = upper[i] if (upper[i] < fu[i - 1] or close[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lower[i] if (lower[i] > fl[i - 1] or close[i - 1] < fl[i - 1]) else fl[i - 1]
        if close[i] > fu[i - 1]:
            trend[i] = 1
        elif close[i] < fl[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
    return pd.Series(trend, index=df.index)


def bollinger(close: pd.Series, n=20, k=2.0):
    mid = close.rolling(n).mean()
    sd = close.rolling(n).std()
    return mid + k * sd, mid, mid - k * sd


def obv(df: pd.DataFrame) -> pd.Series:
    return (np.sign(df["Close"].diff()).fillna(0) * df["Volume"]).cumsum()


def mfi(df: pd.DataFrame, n: int = 14) -> pd.Series:
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    flow = tp * df["Volume"]
    pos = flow.where(tp > tp.shift(), 0).rolling(n).sum()
    neg = flow.where(tp < tp.shift(), 0).rolling(n).sum()
    return (100 - 100 / (1 + pos / neg.replace(0, np.nan))).fillna(50)


def stoch_rsi(close: pd.Series, n: int = 14) -> pd.Series:
    r = rsi(close, n)
    lo, hi = r.rolling(n).min(), r.rolling(n).max()
    return ((r - lo) / (hi - lo).replace(0, np.nan) * 100).fillna(50)


def liquidity_sweep(df: pd.DataFrame, lookback: int = 20, recent: int = 5) -> pd.Series:
    """Bullish liquidity sweep: within the last `recent` bars, price wicked below the
    prior `lookback`-bar swing low (taking out stops) but closed back above it.
    Classic smart-money reversal footprint."""
    prior_low = df["Low"].shift(1).rolling(lookback).min()
    swept = (df["Low"] < prior_low) & (df["Close"] > prior_low)
    return swept.rolling(recent).max().fillna(0).astype(bool)


def bearish_sweep(df: pd.DataFrame, lookback: int = 20, recent: int = 5) -> pd.Series:
    prior_high = df["High"].shift(1).rolling(lookback).max()
    swept = (df["High"] > prior_high) & (df["Close"] < prior_high)
    return swept.rolling(recent).max().fillna(0).astype(bool)


def add_all(df: pd.DataFrame) -> pd.DataFrame:
    """Adds every indicator column to a daily OHLCV frame."""
    d = df.copy()
    c = d["Close"]
    for n in (9, 21, 50, 100, 200):
        d[f"EMA{n}"] = ema(c, n)
    d["RSI"] = rsi(c)
    d["StochRSI"] = stoch_rsi(c)
    d["ATR"] = atr(d)
    d["MACD"], d["MACD_sig"], d["MACD_hist"] = macd(c)
    d["ADX"], d["+DI"], d["-DI"] = adx(d)
    d["Supertrend"] = supertrend(d)
    d["BB_up"], d["BB_mid"], d["BB_lo"] = bollinger(c)
    d["BB_width"] = (d["BB_up"] - d["BB_lo"]) / d["BB_mid"]
    d["OBV"] = obv(d)
    d["OBV_EMA"] = ema(d["OBV"], 20)
    d["MFI"] = mfi(d)
    d["VolSMA20"] = d["Volume"].rolling(20).mean()
    d["VolRatio"] = d["Volume"] / d["VolSMA20"]
    d["SweepBull"] = liquidity_sweep(d)
    d["SweepBear"] = bearish_sweep(d)
    d["High52"] = d["High"].rolling(252, min_periods=60).max()
    d["Low52"] = d["Low"].rolling(252, min_periods=60).min()
    d["Ret5"] = c.pct_change(5)
    d["Ret20"] = c.pct_change(20)
    d["Ret60"] = c.pct_change(60)
    # Volatility-contraction: current BB width vs its 120-day percentile
    d["Squeeze"] = d["BB_width"].rolling(120, min_periods=40).rank(pct=True)
    return d


def weekly(df: pd.DataFrame) -> pd.DataFrame:
    w = df.resample("W-FRI").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    ).dropna()
    w["EMA10"] = ema(w["Close"], 10)
    w["EMA30"] = ema(w["Close"], 30)
    w["RSI"] = rsi(w["Close"])
    return w


def pivots(df: pd.DataFrame, window: int = 60):
    """Nearest swing resistance above and support below the last close."""
    recent = df.tail(window)
    last = df["Close"].iloc[-1]
    highs = recent["High"][(recent["High"] == recent["High"].rolling(5, center=True).max())]
    lows = recent["Low"][(recent["Low"] == recent["Low"].rolling(5, center=True).min())]
    res = highs[highs > last * 1.005]
    sup = lows[lows < last * 0.995]
    return (res.min() if len(res) else np.nan), (sup.max() if len(sup) else np.nan)
