"""Intraday (day-trading) engine for NSE stocks on 5-minute bars.

Implements the setups collected in DAY_TRADING_RESEARCH.md, backtests each of them
on the last ~60 sessions *net of Indian MIS costs*, and reports which ones currently
show a positive expectancy.
"""
import hashlib
import math
import pickle
from datetime import datetime, time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

from data import CACHE
from indicators import atr, ema, macd, rsi

IST = ZoneInfo("Asia/Kolkata")
OPEN, OR_END, FIRST_ENTRY, LAST_ENTRY, SQUARE_OFF, CLOSE = (
    time(9, 15), time(9, 30), time(9, 30), time(14, 45), time(15, 15), time(15, 30))


# ----------------------------------------------------------------------------- data
def market_open_now() -> bool:
    n = datetime.now(IST)
    return n.weekday() < 5 and OPEN <= n.time() <= CLOSE


def get_intraday(tickers: list[str], refresh: bool = False) -> dict[str, pd.DataFrame]:
    """5-minute bars for the last 60 days (Yahoo's limit), IST index.
    Cached per day after the close, and per 5-minute slot while the market is open."""
    n = datetime.now(IST)
    stamp = n.strftime("%Y%m%d") + (f"_{n.hour:02d}{n.minute // 5 * 5:02d}" if market_open_now() else "")
    digest = hashlib.md5(",".join(sorted(tickers)).encode()).hexdigest()[:10]
    key = CACHE / f"intraday_{stamp}_{digest}.pkl"
    if key.exists() and not refresh:
        return pickle.loads(key.read_bytes())
    out = {}
    for i in range(0, len(tickers), 40):
        chunk = tickers[i:i + 40]
        raw = yf.download(chunk, period="60d", interval="5m", group_by="ticker",
                          auto_adjust=False, progress=False, threads=True)
        for t in chunk:
            try:
                df = raw[t] if len(chunk) > 1 else raw
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(-1)
                df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
                idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
                df.index = idx.tz_convert(IST)
                df = df[(df.index.time >= OPEN) & (df.index.time < CLOSE)]
                if len(df) > 300:
                    out[t] = df
            except (KeyError, ValueError):
                continue
    key.write_bytes(pickle.dumps(out))
    return out


# ------------------------------------------------------------------------- features
def features(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["date"] = d.index.date
    d["t"] = d.index.time
    g = d.groupby("date")
    tp = (d.High + d.Low + d.Close) / 3
    cv = g.Volume.cumsum()
    vwap = (tp * d.Volume).groupby(d.date).cumsum() / cv.replace(0, np.nan)
    var = (tp * tp * d.Volume).groupby(d.date).cumsum() / cv.replace(0, np.nan) - vwap ** 2
    d["VWAP"], d["VWAP_sd"] = vwap, np.sqrt(var.clip(lower=0))
    d["bar"] = g.cumcount()
    in_or = d.t < OR_END
    d["ORH"] = d.High.where(in_or).groupby(d.date).transform("max")
    d["ORL"] = d.Low.where(in_or).groupby(d.date).transform("min")
    d["DayHigh"], d["DayLow"] = g.High.cummax(), g.Low.cummin()
    d["DayOpen"] = g.Open.transform("first")
    d["ATR5"] = atr(d, 14)
    d["EMA9"], d["EMA21"] = ema(d.Close, 9), ema(d.Close, 21)
    d["RSI5"] = rsi(d.Close, 14)
    d["MACDh"] = macd(d.Close)[2]
    d["PrevC"] = g.Close.shift(1)
    d["PctAboveVWAP"] = (d.Close > d.VWAP).astype(float).groupby(d.date).cumsum() / (d.bar + 1)
    d["VolRatio"] = d.Volume / d.Volume.rolling(20).mean()
    d["Low3"], d["High3"] = d.Low.rolling(3).min(), d.High.rolling(3).max()
    d["MinC5"], d["MaxC5"] = d.Close.shift(1).rolling(5).min(), d.Close.shift(1).rolling(5).max()

    # same-slot relative volume: cumulative volume vs average of prior 20 sessions at this slot
    cvs = pd.Series(cv.values, index=pd.MultiIndex.from_arrays([d.date, d.bar]))
    table = cvs.unstack()
    base = table.rolling(20, min_periods=5).mean().shift(1)
    d["RVOL"] = (table / base).stack().reindex(list(zip(d.date, d.bar))).values

    # previous-day levels, CPR, floor pivots, Camarilla
    day = g.agg(H=("High", "max"), L=("Low", "min"), C=("Close", "last"))
    p = day.shift(1)
    P = (p.H + p.L + p.C) / 3
    BC = (p.H + p.L) / 2
    TC = 2 * P - BC
    rng = p.H - p.L
    lv = pd.DataFrame({
        "PDH": p.H, "PDL": p.L, "PDC": p.C, "P": P, "BC": np.minimum(BC, TC), "TC": np.maximum(BC, TC),
        "CPRw": (TC - BC).abs() / P * 100,
        "R1": 2 * P - p.L, "S1": 2 * P - p.H, "R2": P + rng, "S2": P - rng,
        "R3": p.C + rng * 1.1 / 4, "S3": p.C - rng * 1.1 / 4,
        "R4": p.C + rng * 1.1 / 2, "S4": p.C - rng * 1.1 / 2,
    })
    d = d.join(lv, on="date")
    d["Gap"] = d.DayOpen / d.PDC - 1
    return d


# --------------------------------------------------------------------------- setups
# Each setup: (mask_fn, stop_fn, target_kind). target_kind: "levels" (next level, else 2R),
# "vwap", "pdc" (gap fill), "2R".
def _setups(d):
    a = d.ATR5
    win = (d.t >= FIRST_ENTRY) & (d.t <= LAST_ENTRY) & d.PDC.notna() & d.ORH.notna()
    S = {}
    # 1 ORB (opening range = 09:15-09:30)
    S["ORB Long"] = (win & (d.RVOL >= 1) & (d.Close > d.ORH) & (d.PrevC <= d.ORH)
                     & (d.Close <= d.ORH + 1.5 * a) & (d.Close > d.VWAP), (d.ORH + d.ORL) / 2, "levels")
    S["ORB Short"] = (win & (d.RVOL >= 1) & (d.Close < d.ORL) & (d.PrevC >= d.ORL)
                      & (d.Close >= d.ORL - 1.5 * a) & (d.Close < d.VWAP), (d.ORH + d.ORL) / 2, "levels")
    # 2 VWAP pullback in trend
    S["VWAP Pullback Long"] = (win & (d.PctAboveVWAP >= 0.7) & (d.EMA9 > d.EMA21)
                               & (d.Low3 <= d.VWAP + 0.3 * a) & (d.Close > d.VWAP) & (d.Close > d.PrevC),
                               np.minimum(d.Low3, d.VWAP) - 0.2 * a, "levels")
    S["VWAP Pullback Short"] = (win & (d.PctAboveVWAP <= 0.3) & (d.EMA9 < d.EMA21)
                                & (d.High3 >= d.VWAP - 0.3 * a) & (d.Close < d.VWAP) & (d.Close < d.PrevC),
                                np.maximum(d.High3, d.VWAP) + 0.2 * a, "levels")
    # 3 Gap and go
    S["Gap&Go Long"] = (win & (d.Gap >= 0.01) & (d.Close > d.ORH) & (d.PrevC <= d.ORH) & (d.Close > d.VWAP),
                        d.VWAP - 0.3 * a, "levels")
    S["Gap&Go Short"] = (win & (d.Gap <= -0.01) & (d.Close < d.ORL) & (d.PrevC >= d.ORL) & (d.Close < d.VWAP),
                         d.VWAP + 0.3 * a, "levels")
    # 4 Gap fill (fade)
    S["Gap Fill Short"] = (win & (d.Gap >= 0.01) & (d.Close < d.VWAP) & (d.Close < d.ORL) & (d.Close > d.PDC),
                           d.VWAP + 0.3 * a, "pdc")
    S["Gap Fill Long"] = (win & (d.Gap <= -0.01) & (d.Close > d.VWAP) & (d.Close > d.ORH) & (d.Close < d.PDC),
                          d.VWAP - 0.3 * a, "pdc")
    # 5 Narrow-CPR trend day
    S["CPR Trend Long"] = (win & (d.CPRw < 0.3) & (d.Close > d.TC) & (d.Close > d.VWAP) & (d.PctAboveVWAP >= 0.6),
                           d.TC - 0.3 * a, "levels")
    S["CPR Trend Short"] = (win & (d.CPRw < 0.3) & (d.Close < d.BC) & (d.Close < d.VWAP) & (d.PctAboveVWAP <= 0.4),
                            d.BC + 0.3 * a, "levels")
    # 6 Previous-day high/low break
    S["PDH Break Long"] = (win & (d.RVOL >= 1) & (d.Close > d.PDH) & (d.MinC5 <= d.PDH), d.PDH - 0.5 * a, "levels")
    S["PDL Break Short"] = (win & (d.RVOL >= 1) & (d.Close < d.PDL) & (d.MaxC5 >= d.PDL), d.PDL + 0.5 * a, "levels")
    # 7 VWAP ±2σ mean reversion
    S["VWAP Reversion Long"] = (win & (d.Close < d.VWAP - 2 * d.VWAP_sd) & (d.RSI5 < 30), d.DayLow - 0.3 * a, "vwap")
    S["VWAP Reversion Short"] = (win & (d.Close > d.VWAP + 2 * d.VWAP_sd) & (d.RSI5 > 70), d.DayHigh + 0.3 * a, "vwap")
    # 8 Camarilla S3 bounce / R3 rejection
    S["Camarilla S3 Long"] = (win & (d.Low.shift(1) <= d.S3 * 1.003) & (d.Close > d.S3) & (d.Close > d.PrevC)
                              & (d.RSI5 < 48) & (d.VolRatio >= 1.2), d.S4 - 0.15 * a, "levels")
    S["Camarilla R3 Short"] = (win & (d.High.shift(1) >= d.R3 * 0.997) & (d.Close < d.R3) & (d.Close < d.PrevC)
                               & (d.RSI5 > 52) & (d.VolRatio >= 1.2), d.R4 + 0.15 * a, "levels")
    # 9 Relative-volume momentum
    S["RVOL Momentum Long"] = (win & (d.RVOL >= 2.5) & (d.Close > d.VWAP) & (d.RSI5 > 50) & (d.EMA9 > d.EMA21)
                               & (d.MACDh > 0) & (d.Close > d.DayOpen), d.Close - 1.5 * a, "2R")
    S["RVOL Momentum Short"] = (win & (d.RVOL >= 2.5) & (d.Close < d.VWAP) & (d.RSI5 < 50) & (d.EMA9 < d.EMA21)
                                & (d.MACDh < 0) & (d.Close < d.DayOpen), d.Close + 1.5 * a, "2R")
    return S


LEVEL_COLS = ["PDH", "PDL", "R1", "R2", "S1", "S2", "R3", "R4", "S3", "S4", "P", "TC", "BC"]


def _plan(row, stop, kind, long, entry):
    a = row.ATR5
    # stop at least 1 ATR(5m) away and never on the wrong side
    stop = min(stop, entry - a) if long else max(stop, entry + a)
    risk = abs(entry - stop)
    if kind == "vwap":
        tgt = row.VWAP
    elif kind == "pdc":
        tgt = row.PDC
    elif kind == "2R":
        tgt = entry + 2 * risk if long else entry - 2 * risk
    else:
        lv = np.array([row[c] for c in LEVEL_COLS] + [row.DayHigh if long else row.DayLow], dtype=float)
        lv = lv[~np.isnan(lv)]
        ok = lv[lv >= entry + 1.5 * risk] if long else lv[lv <= entry - 1.5 * risk]
        tgt = (ok.min() if long else ok.max()) if len(ok) else (entry + 2 * risk if long else entry - 2 * risk)
    rr = (tgt - entry) / risk if long else (entry - tgt) / risk
    return stop, tgt, risk, rr


# ---------------------------------------------------------------------------- costs
def mis_costs(entry, exit_, qty, long):
    """Round-trip Indian MIS equity costs incl. 3 bps slippage per side. Works on arrays."""
    entry, exit_, qty, long = map(np.asarray, (entry, exit_, qty, long))
    buy, sell = np.where(long, entry, exit_), np.where(long, exit_, entry)
    bv, sv = buy * qty, sell * qty
    brok = np.minimum(20, 0.0003 * bv) + np.minimum(20, 0.0003 * sv)
    exch = 0.0000297 * (bv + sv)
    sebi = 1e-6 * (bv + sv)
    return (brok + 0.00025 * sv + exch + sebi + 0.00003 * bv + 0.18 * (brok + exch + sebi)
            + 0.0003 * (bv + sv))


# ---------------------------------------------------------------- events & simulation
DEFAULT = dict(window="all", trend=False, market=False, rvol=0.0, stop_atr=1.0, target="levels")
WINDOWS = {"all": LAST_ENTRY, "morning": time(11, 30)}


def daily_bias(daily: pd.DataFrame) -> pd.Series:
    """+1 / -1 / 0 trend bias known at the open of each session (from the prior day's close)."""
    c = daily.Close
    e20, e50 = ema(c, 20), ema(c, 50)
    b = np.where((c > e20) & (e20 > e50), 1, np.where((c < e20) & (e20 < e50), -1, 0))
    s = pd.Series(b, index=daily.index.date).shift(1)
    return s[~s.index.duplicated(keep="last")]


def prepare(df: pd.DataFrame, daily: pd.DataFrame | None = None, nifty: pd.DataFrame | None = None) -> pd.DataFrame:
    d = features(df)
    same_next = d.date.shift(-1) == d.date
    d["NextOpen"] = d.Open.shift(-1).where(same_next)
    pos = pd.Series(np.arange(len(d)), index=d.index)
    sq = pos[d.t >= SQUARE_OFF].groupby(d.date[d.t >= SQUARE_OFF]).first()
    last_bar = pos.groupby(d.date).last()
    d["SqIdx"] = d.date.map(sq).fillna(-1).astype(int)
    d["DayEnd"] = d.date.map(last_bar).astype(int)
    d["Bias"] = d.date.map(daily_bias(daily)).fillna(0) if daily is not None else 0
    d["MktBias"] = d.date.map(daily_bias(nifty)).fillna(0) if nifty is not None else 0
    return d


def events(t: str, d: pd.DataFrame) -> pd.DataFrame:
    """Every bar on which any setup's condition is true."""
    parts = []
    for name, (mask, stop_s, kind) in _setups(d).items():
        idx = np.where(mask.fillna(False).values)[0]
        if len(idx):
            parts.append(pd.DataFrame({"i": idx, "Setup": name, "StopBase": stop_s.values[idx], "Kind": kind,
                                       "Side": 1 if name.endswith("Long") else -1}))
    if not parts:
        return pd.DataFrame()
    ev = pd.concat(parts, ignore_index=True)
    cols = ["date", "t", "Close", "NextOpen", "ATR5", "VWAP", "PDC", "RVOL", "Bias", "MktBias", "SqIdx", "DayEnd",
            "DayHigh", "DayLow"] + LEVEL_COLS
    for c in cols:
        ev[c] = d[c].values[ev.i.values]
    ev["Ticker"] = t
    return ev


def select(ev: pd.DataFrame, window="all", trend=False, rvol=0.0, market=False) -> pd.DataFrame:
    """Apply entry filters, then keep the first signal per stock/setup/day."""
    m = ev.t <= WINDOWS[window]
    if trend:
        m &= ev.Side == ev.Bias
    if market:
        m &= ev.Side == ev.MktBias
    if rvol:
        m &= ev.RVOL >= rvol
    return ev[m].sort_values("i").groupby(["Ticker", "Setup", "date"], sort=False).head(1)


def simulate(ev: pd.DataFrame, d: pd.DataFrame, exits: list[tuple[float, str]],
             risk_inr=1000, capital=100000, leverage=5) -> pd.DataFrame:
    """Simulate each selected event under each (stop_atr, target) exit rule.
    target: 'levels' (next level ≥1.5R else 2R), '2R', '3R', 'EOD' (hold to 15:15)."""
    H, L, C = d.High.values, d.Low.values, d.Close.values
    last_date = d.date.iloc[-1]
    out = []
    for r in ev.itertuples(index=False):
        long = r.Side > 0
        live = np.isnan(r.NextOpen)
        entry = r.Close if live else r.NextOpen
        end = r.SqIdx if r.SqIdx >= 0 else (-1 if r.date == last_date else r.DayEnd)
        j = r.i + 1
        if not live and end >= j:
            lo, hi = L[j:end + 1], H[j:end + 1]
        else:
            lo = hi = None
        lv = np.array([getattr(r, c) for c in LEVEL_COLS] + [r.DayHigh if long else r.DayLow], dtype=float)
        lv = lv[~np.isnan(lv)]
        for k_stop, tgt_rule in exits:
            stop = min(r.StopBase, entry - k_stop * r.ATR5) if long else max(r.StopBase, entry + k_stop * r.ATR5)
            risk = abs(entry - stop)
            if not np.isfinite(risk) or risk <= 0:
                continue
            if r.Kind == "vwap":
                tgt, min_rr = r.VWAP, 1.0
            elif r.Kind == "pdc":
                tgt, min_rr = r.PDC, 1.0
            elif tgt_rule == "EOD":
                tgt, min_rr = np.nan, 0
            elif tgt_rule in ("2R", "3R") or r.Kind == "2R":
                n = 3 if tgt_rule == "3R" else 2
                tgt, min_rr = entry + n * risk * r.Side, 0
            else:
                ok = lv[lv >= entry + 1.5 * risk] if long else lv[lv <= entry - 1.5 * risk]
                tgt = (ok.min() if long else ok.max()) if len(ok) else entry + 2 * risk * r.Side
                min_rr = 1.5
            rr = (tgt - entry) * r.Side / risk if np.isfinite(tgt) else np.nan
            if min_rr and not (rr >= min_rr):
                continue
            rec = dict(Ticker=r.Ticker, Setup=r.Setup, Date=r.date, SignalTime=str(r.t)[:5],
                       Side="Long" if long else "Short", StopATR=k_stop, TargetRule=tgt_rule,
                       Entry=round(entry, 2), Stop=round(stop, 2), Target=round(tgt, 2) if np.isfinite(tgt) else np.nan,
                       RR=round(rr, 2) if np.isfinite(rr) else np.nan, Risk=risk, Exit=np.nan, ExitWhy="open")
            if lo is not None:
                s_hit = np.argmax(lo <= stop) if long else np.argmax(hi >= stop)
                s_ok = (lo[s_hit] <= stop) if long else (hi[s_hit] >= stop)
                if np.isfinite(tgt):
                    t_hit = np.argmax(hi >= tgt) if long else np.argmax(lo <= tgt)
                    t_ok = (hi[t_hit] >= tgt) if long else (lo[t_hit] <= tgt)
                else:
                    t_ok = False
                if s_ok and (not t_ok or s_hit <= t_hit):
                    rec.update(Exit=stop, ExitWhy="stop")
                elif t_ok:
                    rec.update(Exit=tgt, ExitWhy="target")
                else:
                    rec.update(Exit=C[end], ExitWhy="time" if r.SqIdx >= 0 else "eod")
            out.append(rec)
    tr = pd.DataFrame(out)
    if tr.empty:
        return tr
    done = tr.ExitWhy != "open"
    long = (tr.Side == "Long").values
    qty = np.maximum(1, np.minimum(np.floor(risk_inr / tr.Risk), np.floor(capital * leverage / tr.Entry)))
    pnl = (tr.Exit - tr.Entry) * np.where(long, 1, -1) * qty
    cost = mis_costs(tr.Entry.values, tr.Exit.values, qty.values, long)
    tr["GrossR"] = np.where(done, pnl / (tr.Risk * qty), np.nan).round(3)
    tr["NetR"] = np.where(done, (pnl - cost) / (tr.Risk * qty), np.nan).round(3)
    tr["Risk"] = tr.Risk.round(2)
    return tr


def scan_stock(t, df, daily=None, params: dict | None = None, risk_inr=1000, capital=100000, nifty=None):
    """Backtest + latest signals for one stock.
    params: {setup: {window, trend, rvol, stop_atr, target}}; setups not listed use DEFAULT."""
    d = prepare(df, daily, nifty)
    ev = events(t, d)
    if ev.empty:
        return pd.DataFrame(), d
    params = params or {}
    groups = {}
    for s in ev.Setup.unique():
        p = {**DEFAULT, **params.get(s, {})}
        groups.setdefault(tuple(p[k] for k in ("window", "trend", "market", "rvol", "stop_atr", "target")), []).append(s)
    parts = []
    for (w, tr_, mk, rv, k, tg), setups in groups.items():
        sel = select(ev[ev.Setup.isin(setups)], w, tr_, rv, mk)
        parts.append(simulate(sel, d, [(k, tg)], risk_inr, capital))
    return pd.concat(parts, ignore_index=True), d


def setup_stats(trades: pd.DataFrame, min_trades: int = 30) -> pd.DataFrame:
    done = trades.dropna(subset=["NetR"])
    if done.empty:
        return pd.DataFrame()

    def agg(g):
        w, l = g.NetR[g.NetR > 0].sum(), -g.NetR[g.NetR <= 0].sum()
        return pd.Series({
            "Trades": len(g), "Win%": round((g.NetR > 0).mean() * 100, 1),
            "AvgGrossR": round(g.GrossR.mean(), 3), "AvgNetR": round(g.NetR.mean(), 3),
            "AvgCostR": round((g.GrossR - g.NetR).mean(), 3),
            "TotalNetR": round(g.NetR.sum(), 1),
            "ProfitFactor": round(w / l, 2) if l > 0 else np.nan,
            "Target%": round((g.ExitWhy == "target").mean() * 100, 1),
            "Stop%": round((g.ExitWhy == "stop").mean() * 100, 1),
        })
    st = done.groupby("Setup")[["NetR", "GrossR", "ExitWhy"]].apply(agg)
    st["Validated"] = (st.Trades >= min_trades) & (st.AvgNetR > 0)
    return st.sort_values("AvgNetR", ascending=False)
