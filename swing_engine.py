"""Daily swing-trading engine (delivery / CNC, long only — no intraday).

* 10 classic swing setups evaluated on daily candles (signal at the close, buy next day's open)
* vectorised backtester: every signal × stop width × exit rule × max holding period
* Indian delivery costs: STT 0.1% both sides, stamp 0.015% buy, exchange + SEBI + GST, DP charge, slippage
"""
import numpy as np
import pandas as pd

from indicators import add_all, ema, rsi

# ----------------------------------------------------------------------- parameters
STOP_ATR = [1.5, 2.0, 3.0]                       # initial stop distance (ATR multiples)
EXITS = ["2R", "3R", "trail", "ema21", "ema5"]   # target / exit rule
HOLDS = {10: "Days (≤2 weeks)", 30: "Weeks (≤6 weeks)", 60: "Months (≤3 months)"}
TRAIL_ATR = 3.0      # chandelier trail: highest high since entry − 3×ATR
MAX_STOP_ATR = 4.0   # structural stops are capped at 4×ATR
CHASE_ATR = 1.0      # skip the trade if next open gaps more than 1×ATR above the signal close
COOLDOWN = 5         # bars before the same setup can fire again on the same stock
W = max(HOLDS)

EXIT_TEXT = {
    "2R": "Target = entry + 2×risk",
    "3R": "Target = entry + 3×risk",
    "trail": f"No fixed target; trail stop at highest high since entry − {TRAIL_ATR:g}×ATR",
    "ema21": "No fixed target; sell when a day closes below EMA21",
    "ema5": "Sell on the first close above EMA5 (mean-reversion exit)",
}


# ------------------------------------------------------------------------- features
def prepare(df: pd.DataFrame, nifty: pd.DataFrame) -> pd.DataFrame:
    d = add_all(df)
    c = d.Close
    d["EMA5"] = ema(c, 5)
    d["RSI2"] = rsi(c, 2)
    d["Hi55"] = d.High.shift(1).rolling(55).max()
    d["Hi20"] = d.High.shift(1).rolling(20).max()
    d["Lo20"] = d.Low.shift(1).rolling(20).min()
    d["Lo10"] = d.Low.rolling(10).min()
    d["Lo3"] = d.Low.rolling(3).min()
    rng = d.High - d.Low
    d["NR7"] = rng <= rng.rolling(7).min()
    n = nifty.Close.reindex(d.index).ffill()
    d["RS63"] = c.pct_change(63) - n.pct_change(63)
    ne50 = ema(nifty.Close, 50).reindex(d.index).ffill()
    ne200 = ema(nifty.Close, 200).reindex(d.index).ffill()
    d["MktOK"] = (n > ne50) & (ne50 > ne200 * 0.98)   # NIFTY uptrend regime
    return d


def setups(d: pd.DataFrame) -> dict:
    """name -> (signal mask, structural stop level, one-line rule)."""
    c, o, h, l = d.Close, d.Open, d.High, d.Low
    up = (c > d.EMA50) & (d.EMA50 > d.EMA200)
    S = {
        "Trend Pullback": (
            up & (d.EMA50 > d.EMA50.shift(10)) & (l <= d.EMA21 * 1.01) & (c > d.EMA21)
            & (c > h.shift(1)) & d.RSI.between(40, 60), d.Lo3,
            "Uptrend (Close>EMA50>EMA200), dip to EMA21, today closes above yesterday's high, RSI 40-60"),
        "55-Day Breakout": (
            (c > d.Hi55) & (c.shift(1) <= d.Hi55.shift(1)) & (d.VolRatio >= 1.5) & (c > d.EMA200), d.Lo10,
            "Close above 55-day high on ≥1.5× average volume, above EMA200 (Turtle/Darvas style)"),
        "Squeeze Breakout": (
            (d.Squeeze.shift(1).rolling(5).min() < 0.2) & (c > d.BB_up) & (d.VolRatio >= 1.3) & (c > d.EMA50),
            d.BB_mid, "Bollinger width in bottom 20% (volatility contraction), then close above upper band on volume"),
        "Liquidity Sweep Reversal": (
            (l < d.Lo20) & (c > d.Lo20) & (c > o) & (c > d.EMA200), l,
            "Wick below 20-day swing low (stop hunt) but closes back above it, green candle, above EMA200"),
        "RSI-2 Mean Reversion": (
            (c > d.EMA200) & (d.RSI2 < 10), c * np.nan,
            "Long-term uptrend (above EMA200) and 2-period RSI below 10 (short-term oversold)"),
        "EMA 21/50 Cross": (
            (d.EMA21 > d.EMA50) & (d.EMA21.shift(1) <= d.EMA50.shift(1)) & (d.ADX > 20) & (c > d.EMA200 * 0.97),
            d.Lo10, "EMA21 crosses above EMA50 with ADX > 20"),
        "MACD Cross in Uptrend": (
            up & (d.MACD > d.MACD_sig) & (d.MACD.shift(1) <= d.MACD_sig.shift(1)), d.Lo10,
            "MACD crosses above signal line while Close>EMA50>EMA200"),
        "RS Leader 20D High": (
            (d.RS63 > 0.10) & (c > d.Hi20) & (c.shift(1) <= d.Hi20.shift(1)) & (c > d.EMA50), d.Lo10,
            "Beat NIFTY by >10% over 3 months and makes a fresh 20-day closing high"),
        "Supertrend Flip": (
            (d.Supertrend == 1) & (d.Supertrend.shift(1) == -1) & (d.VolRatio >= 1.2), d.Lo10,
            "Supertrend(10,3) flips bullish on ≥1.2× volume"),
        "NR7 Breakout": (
            d.NR7.shift(1).fillna(False).astype(bool) & (c > h.shift(1)) & up, l.shift(1),
            "Yesterday was the narrowest range of 7 days; today closes above it in an uptrend"),
    }
    return S


def events(t: str, d: pd.DataFrame) -> pd.DataFrame:
    """Signal bars (after EMA200 warm-up) with a per-setup cooldown."""
    parts = []
    for name, (mask, base, _) in setups(d).items():
        m = mask.fillna(False).values.copy()
        m[:200] = False
        idx = np.where(m)[0]
        keep, last = [], -10**9
        for i in idx:
            if i - last >= COOLDOWN:
                keep.append(i)
                last = i
        if keep:
            k = np.array(keep)
            parts.append(pd.DataFrame({"i": k, "Setup": name, "Base": base.values[k]}))
    if not parts:
        return pd.DataFrame()
    ev = pd.concat(parts, ignore_index=True)
    ev["Ticker"] = t
    ev["Date"] = d.index[ev.i]
    ev["MktOK"] = d.MktOK.values[ev.i]
    return ev


# ---------------------------------------------------------------------------- costs
def delivery_costs(buy_price, sell_price, qty, brokerage=0.0):
    bv, sv = buy_price * qty, sell_price * qty
    exch = 0.0000297 * (bv + sv)
    sebi = 1e-6 * (bv + sv)
    return (0.001 * (bv + sv) + 0.00015 * bv + exch + sebi + 0.18 * (exch + sebi + 2 * brokerage)
            + 2 * brokerage + 15.93 + 0.0005 * (bv + sv))   # DP charge per sell + 5 bps slippage/side


def initial_stop(entry, base, atr, k):
    s = np.where(np.isnan(base), entry - k * atr, np.minimum(base, entry - k * atr))
    return np.maximum(s, entry - MAX_STOP_ATR * atr)


# ------------------------------------------------------------------------- backtest
def simulate(ev: pd.DataFrame, d: pd.DataFrame, risk_inr: float = 10000, capital: float = 1_000_000) -> pd.DataFrame:
    """Every event × STOP_ATR × EXITS × HOLDS. Returns long-form results (completed trades only)."""
    n = len(d)
    i = ev.i.values
    j = i + 1
    ok = j < n
    i, j, ev = i[ok], j[ok], ev[ok]
    O, H, L, C = (d[c].values for c in ("Open", "High", "Low", "Close"))
    E21, E5, ATR = d.EMA21.values, d.EMA5.values, d.ATR.values
    entry, atr = O[j], ATR[i]
    chase = entry <= C[i] + CHASE_ATR * atr
    i, j, ev, entry, atr = i[chase], j[chase], ev[chase], entry[chase], atr[chase]
    if not len(i):
        return pd.DataFrame()
    win = j[:, None] + np.arange(W)
    valid = win < n
    wc = np.minimum(win, n - 1)

    def M(a):
        x = a[wc].astype(float)
        x[~valid] = np.nan
        return x
    O_, H_, L_, C_, E21_, E5_ = M(O), M(H), M(L), M(C), M(E21), M(E5)
    prevmax = np.concatenate([np.full((len(i), 1), -np.inf), np.fmax.accumulate(H_, axis=1)[:, :-1]], axis=1)

    def first(mask, lim):
        m = mask[:, :lim]
        return np.where(m.any(1), m.argmax(1), W)

    out = []
    rows = np.arange(len(i))
    for k in STOP_ATR:
        stop0 = initial_stop(entry, ev.Base.values, atr, k)
        risk = entry - stop0
        good = risk > 0
        qty = np.maximum(1, np.minimum(np.floor(risk_inr / np.where(good, risk, 1)), np.floor(0.2 * capital / entry)))
        for ex in EXITS:
            if ex == "trail":
                stopM = np.maximum(stop0[:, None], prevmax - TRAIL_ATR * atr[:, None])
            else:
                stopM = np.repeat(stop0[:, None], W, axis=1)
            s_hit = L_ <= stopM
            s_fill = np.minimum(stopM, O_)
            if ex in ("2R", "3R"):
                tgt = entry + (2 if ex == "2R" else 3) * risk
                t_hit = H_ >= tgt[:, None]
                t_fill = np.maximum(tgt[:, None], O_)
            else:
                t_hit = np.zeros_like(s_hit)
                t_fill = O_
            cond = (C_ < E21_) if ex == "ema21" else (C_ > E5_) if ex == "ema5" else np.zeros_like(s_hit)
            for hold in HOLDS:
                s, tg, cd = first(s_hit, hold), first(t_hit, hold), first(cond, hold)
                e = np.minimum.reduce([s, tg, cd, np.full(len(i), hold - 1)])
                done = valid[rows, np.minimum(e, W - 1)] & good
                why = np.where(s == e, "stop", np.where(tg == e, "target", np.where(cd == e, "rule", "time")))
                px = np.where(why == "stop", s_fill[rows, e], np.where(why == "target", t_fill[rows, e], C_[rows, e]))
                pnl = (px - entry) * qty
                cost = delivery_costs(entry, px, qty)
                out.append(pd.DataFrame({
                    "Ticker": ev.Ticker.values, "Setup": ev.Setup.values, "Date": ev.Date.values,
                    "MktOK": ev.MktOK.values, "StopATR": k, "Exit": ex, "Hold": hold,
                    "Entry": entry, "ExitPx": px, "Why": why, "Days": e + 1,
                    "GrossR": pnl / (risk * qty), "NetR": (pnl - cost) / (risk * qty),
                    "RetPct": (px / entry - 1) * 100, "done": done})[done])
    res = pd.concat(out, ignore_index=True)
    res[["GrossR", "NetR", "RetPct"]] = res[["GrossR", "NetR", "RetPct"]].astype("float32")
    return res


def summarize(g: pd.DataFrame) -> pd.Series:
    r = g.NetR
    loss = -r[r <= 0].sum()
    return pd.Series({"n": len(r), "avgR": r.mean(), "win": (r > 0).mean() * 100,
                      "pf": r[r > 0].sum() / loss if loss > 0 else np.nan, "gross": g.GrossR.mean(),
                      "days": g.Days.mean(), "ret": g.RetPct.mean()})


# ------------------------------------------------------------------- live trade plan
def plan(d: pd.DataFrame, base: float, p: dict, capital: float, risk_pct: float) -> dict:
    """Plan for a signal on the latest bar: buy at next open (limit = close + 1 ATR)."""
    x = d.iloc[-1]
    entry = float(x.Close)
    atr = float(x.ATR)
    stop = float(initial_stop(np.array([entry]), np.array([base]), np.array([atr]), p["stop_atr"])[0])
    risk = entry - stop
    tgt = entry + (2 if p["exit"] == "2R" else 3) * risk if p["exit"] in ("2R", "3R") else np.nan
    qty = int(max(0, min(capital * risk_pct / 100 // risk, capital * 0.2 // entry))) if risk > 0 else 0
    return dict(RefPrice=round(entry, 2), BuyLimit=round(entry + CHASE_ATR * atr, 2), Stop=round(stop, 2),
                StopPct=round(risk / entry * 100, 2), Target=round(tgt, 2) if np.isfinite(tgt) else None,
                Ref2R=round(entry + 2 * risk, 2), ExitRule=EXIT_TEXT[p["exit"]], MaxHoldDays=p["hold"],
                Qty=qty, Capital=round(qty * entry, 0), RiskINR=round(qty * risk, 0), ATR=round(atr, 2))
