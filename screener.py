"""Core screener: scores every stock on trend, momentum, volume, setup, relative
strength, fundamentals and the AI probability, then builds a trade plan."""
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from ai_model import SwingAI
from data import get_fundamentals, get_prices
import quality
from indicators import add_all, mansfield_rs, pivots, weekly
from rotation import breadth_now, sector_rrg
from universe import BENCHMARK, SECTORS, to_ticker

MODES = {
    # horizon in trading days, ATR multiples for stop / targets
    "Weekly": dict(horizon=10, stop_mult=1.5, t1_r=1.5, t2_r=2.5, label_target=2.0),
    "Monthly": dict(horizon=22, stop_mult=2.0, t1_r=2.0, t2_r=3.5, label_target=3.0),
}


@dataclass
class Settings:
    mode: str = "Weekly"
    exchange: str = "NSE"
    sectors: list = field(default_factory=lambda: list(SECTORS))
    per_sector: int = 5
    min_turnover_cr: float = 10.0       # 20-day avg traded value, ₹ crore
    require_above_ema200: bool = True
    max_rsi: float = 78.0
    use_fundamentals: bool = True
    use_ai: bool = True
    ai_weight: float = 0.30            # share of final score from AI probability
    refresh: bool = False


def _score_technical(d: pd.DataFrame, w: pd.DataFrame, bench: pd.DataFrame):
    """Returns (score 0-80, reasons list, sub-scores dict)."""
    x, p = d.iloc[-1], d.iloc[-2]
    r, s = [], {}

    # ---- Trend (25)
    t = 0
    if x.Close > x.EMA21 > x.EMA50: t += 7; r.append("Price > EMA21 > EMA50")
    if x.EMA50 > x.EMA200: t += 6; r.append("EMA50 above EMA200 (golden alignment)")
    if d.EMA200.iloc[-1] > d.EMA200.iloc[-20]: t += 3
    if x.Supertrend == 1: t += 4; r.append("Supertrend bullish")
    wx = w.iloc[-1]
    if wx.Close > wx.EMA10 > wx.EMA30: t += 5; r.append("Weekly trend up (W-EMA10 > W-EMA30)")
    s["Trend"] = t

    # ---- Momentum (20)
    m = 0
    if 50 <= x.RSI <= 68: m += 7; r.append(f"RSI {x.RSI:.0f} in bullish zone")
    elif 68 < x.RSI <= 75: m += 4
    elif 40 <= x.RSI < 50 and x.RSI > p.RSI: m += 3
    if x.MACD_hist > 0: m += 3
    if x.MACD_hist > p.MACD_hist and x.MACD > x.MACD_sig: m += 3; r.append("MACD histogram rising")
    if x.ADX >= 20 and x["+DI"] > x["-DI"]: m += 4; r.append(f"ADX {x.ADX:.0f} with +DI lead")
    if 20 <= x.StochRSI <= 85 and x.StochRSI > d.StochRSI.iloc[-3]: m += 3
    s["Momentum"] = m

    # ---- Volume (15)
    v = 0
    up_vol = d.tail(10)
    acc = (up_vol.Volume[up_vol.Close > up_vol.Open].sum()) / max(up_vol.Volume.sum(), 1)
    if x.VolRatio >= 1.5 and x.Close > p.Close: v += 5; r.append(f"Volume surge {x.VolRatio:.1f}x on up day")
    elif x.VolRatio >= 1.1: v += 2
    if x.OBV > x.OBV_EMA: v += 4; r.append("OBV above its EMA (accumulation)")
    if acc > 0.6: v += 3
    if 50 <= x.MFI <= 80: v += 3
    s["Volume"] = v

    # ---- Setup (10)
    u = 0
    if bool(x.SweepBull): u += 4; r.append("Bullish liquidity sweep of swing low")
    if d.Squeeze.iloc[-6:-1].min() < 0.25 and x.Close > x.BB_mid: u += 3; r.append("Volatility squeeze resolving up")
    if x.Close >= 0.9 * x.High52: u += 2; r.append("Within 10% of 52-week high")
    if abs(x.Close - x.EMA21) / x.ATR < 0.8 and x.Close > x.EMA50: u += 2; r.append("Pullback near EMA21")
    if bool(x.SweepBear): u -= 3; r.append("⚠ Bearish sweep of swing high")
    s["Setup"] = max(u, 0)

    # ---- Relative strength vs NIFTY (10)
    b = bench["Close"]
    rs = x.Ret60 - (b.iloc[-1] / b.iloc[-61] - 1)
    rs20 = x.Ret20 - (b.iloc[-1] / b.iloc[-21] - 1)
    q = (5 if rs > 0.05 else 3 if rs > 0 else 0) + (5 if rs20 > 0.02 else 3 if rs20 > 0 else 0)
    if rs > 0: r.append(f"Outperforming NIFTY by {rs*100:.1f}% (3M)")
    s["RelStrength"] = q

    return sum(s.values()), r, s, rs


def _trend_template(d: pd.DataFrame, bench: pd.DataFrame) -> bool:
    """Mark Minervini's stage-2 trend template on the latest bar."""
    c = d.Close
    s50, s150, s200 = c.rolling(50).mean(), c.rolling(150).mean(), c.rolling(200).mean()
    b = bench.Close.reindex(d.index).ffill()
    rs = c.pct_change(63).iloc[-1] - b.pct_change(63).iloc[-1]
    x = c.iloc[-1]
    return bool(x > s50.iloc[-1] > s150.iloc[-1] > s200.iloc[-1] and s200.iloc[-1] > s200.iloc[-23]
                and x >= 1.3 * d.Low52.iloc[-1] and x >= 0.75 * d.High52.iloc[-1] and rs > 0)


def _score_quality(q) -> tuple[int, list]:
    """Adjustment (−5 … +4) from forensic/quality scores (Piotroski, Altman, Beneish, cash conversion, ROIC)."""
    if q is None:
        return 0, []
    adj, r = 0, []
    qs = q.QualityScore
    if qs == qs:
        if qs >= 75: adj += 4; r.append(f"High quality ({quality.badge_text(q)})")
        elif qs >= 60: adj += 2
        elif qs < 45: adj -= 2
    if q.QualityFlags:
        adj -= 3; r.append("⚠ " + q.QualityFlags)
    return adj, r


def _score_fundamental(f: pd.Series):
    """Returns (score 0-20, reasons)."""
    g, r = 0, []
    def ok(v): return v is not None and not (isinstance(v, float) and np.isnan(v))
    if ok(f.ROE):
        if f.ROE >= 0.18: g += 5; r.append(f"ROE {f.ROE*100:.0f}%")
        elif f.ROE >= 0.12: g += 3
    if ok(f.DebtEq):
        if f.DebtEq < 50: g += 4; r.append("Low debt")
        elif f.DebtEq < 120: g += 2
    else:
        g += 2  # banks/NBFCs: D/E not meaningful on Yahoo
    if ok(f.RevGrowth):
        if f.RevGrowth >= 0.12: g += 4; r.append(f"Revenue growth {f.RevGrowth*100:.0f}%")
        elif f.RevGrowth > 0: g += 2
    if ok(f.EPSGrowth):
        if f.EPSGrowth >= 0.15: g += 4; r.append(f"EPS growth {f.EPSGrowth*100:.0f}%")
        elif f.EPSGrowth > 0: g += 2
    if ok(f.PE) and 0 < f.PE < 60: g += 3
    return min(g, 20), r


def _trade_plan(d: pd.DataFrame, cfg: dict):
    x = d.iloc[-1]
    a = x.ATR
    hi20 = d.High.iloc[-20:].max()
    res, sup = pivots(d)
    if x.Close >= hi20 * 0.98 and x.VolRatio >= 1.2:
        setup = "Breakout"
        entry = round(max(hi20, x.Close) * 1.002, 2)
        entry_note = f"Buy above {entry} (stop-buy over 20-day high)"
    elif abs(x.Close - x.EMA21) / a < 1.0:
        setup = "Pullback-to-EMA21"
        entry = round(max(x.EMA21, x.Close - 0.3 * a), 2)
        entry_note = f"Buy zone {round(x.EMA21, 2)} – {round(x.Close, 2)}"
    else:
        setup = "Trend-continuation"
        entry = round(x.Close - 0.5 * a, 2)
        entry_note = f"Limit buy near {entry} (0.5 ATR dip)"

    stop = entry - cfg["stop_mult"] * a
    if not np.isnan(sup) and entry - 2.5 * a < sup < entry - 0.8 * a:
        stop = sup - 0.25 * a  # just under swing support
    stop = round(stop, 2)
    risk = entry - stop
    t1, t2 = round(entry + cfg["t1_r"] * risk, 2), round(entry + cfg["t2_r"] * risk, 2)
    exit_rule = ("Exit on daily close below EMA21 or at T2; move stop to entry after T1"
                 if cfg["horizon"] <= 10 else
                 "Exit on weekly close below 10-week EMA or at T2; trail stop to T1 after T2 hit")
    review = (pd.Timestamp(date.today()) + pd.offsets.BDay(cfg["horizon"])).date()
    return dict(Setup=setup, Entry=entry, EntryNote=entry_note, StopLoss=stop,
                Target1=t1, Target2=t2, RiskPct=round(risk / entry * 100, 2),
                RR_T2=round((t2 - entry) / risk, 2), Resistance=None if np.isnan(res) else round(res, 2),
                ExitRule=exit_rule, TimeExit=str(review))


def market_regime(bench: pd.DataFrame) -> dict:
    d = add_all(bench)
    x = d.iloc[-1]
    state = ("Bullish" if x.Close > x.EMA50 > x.EMA200 else
             "Bearish" if x.Close < x.EMA50 < x.EMA200 else "Neutral / Choppy")
    return dict(state=state, close=round(x.Close, 2), rsi=round(x.RSI, 1),
                ema50=round(x.EMA50, 2), ema200=round(x.EMA200, 2), adx=round(x.ADX, 1),
                asof=str(d.index[-1].date()))


def run(settings: Settings, progress=lambda msg, frac: None):
    cfg = MODES[settings.mode]
    sym_sector = {to_ticker(s, settings.exchange): sec
                  for sec in settings.sectors for s in SECTORS[sec]}
    tickers = list(sym_sector)

    progress("Downloading 3 years of daily prices…", 0.05)
    prices = get_prices(tickers + [BENCHMARK], refresh=settings.refresh)
    bench = prices.pop(BENCHMARK)
    regime = market_regime(bench)

    progress("Computing indicators…", 0.30)
    frames = {t: add_all(df) for t, df in prices.items()}
    bench_ret60 = bench["Close"].pct_change(60)

    ai_prob, ai_metrics = pd.Series(dtype=float), {}
    if settings.use_ai:
        progress("Training AI model (walk-forward validated)…", 0.45)
        ai = SwingAI(cfg["horizon"], cfg["label_target"], cfg["stop_mult"])
        ai_prob = ai.fit_predict(frames, bench_ret60)
        ai_metrics = ai.metrics

    fund, qual = pd.DataFrame(), None
    if settings.use_fundamentals:
        progress("Fetching fundamentals + annual statements…", 0.70)
        fund = get_fundamentals(list(frames), refresh=settings.refresh)
        try:
            qual = quality.analyse(list(frames), sym_sector, refresh=settings.refresh)
        except Exception:
            qual = None

    progress("Scoring & building trade plans…", 0.90)
    rows = []
    for t, d in frames.items():
        x = d.iloc[-1]
        turnover_cr = (d.Close * d.Volume).tail(20).mean() / 1e7
        tech, reasons, sub, rs = _score_technical(d, weekly(d), bench)
        fscore, freasons = (_score_fundamental(fund.loc[t]) if t in fund.index else (0, []))
        q = qual.loc[t] if qual is not None and t in qual.index else None
        qadj, qreasons = _score_quality(q)
        fscore = int(np.clip(fscore + qadj, 0, 20))
        freasons = freasons + qreasons
        tt = _trend_template(d, bench)
        if tt:
            reasons.append("Minervini trend template ✓")
        rule = (tech + fscore) / (100 if settings.use_fundamentals else 80) * 100
        p = float(ai_prob.get(t, np.nan)) if settings.use_ai else np.nan
        final = rule if np.isnan(p) else (1 - settings.ai_weight) * rule + settings.ai_weight * p * 100

        flags = []
        if turnover_cr < settings.min_turnover_cr: flags.append("Low liquidity")
        if settings.require_above_ema200 and x.Close < x.EMA200: flags.append("Below EMA200")
        if x.RSI > settings.max_rsi: flags.append("Overbought")
        if x.Supertrend != 1 and x.Close < x.EMA50: flags.append("Downtrend")

        name = fund.loc[t, "Name"] if t in fund.index and fund.loc[t, "Name"] else t
        f = fund.loc[t] if t in fund.index else pd.Series(dtype=object)
        rows.append({
            "Sector": sym_sector[t], "Ticker": t, "Name": name,
            "Close": round(x.Close, 2), "Score": round(final, 1), "RuleScore": round(rule, 1),
            "AI_Prob": None if np.isnan(p) else round(p * 100, 1),
            **sub, "Fundamental": fscore,
            "RSI": round(x.RSI, 1), "ADX": round(x.ADX, 1), "VolRatio": round(x.VolRatio, 2),
            "Chg5D%": round(x.Ret5 * 100, 2), "Chg20D%": round(x.Ret20 * 100, 2),
            "RS_vs_Nifty%": round(rs * 100, 2), "Turnover_Cr": round(turnover_cr, 1),
            "TrendTemplate": tt, "Mansfield": round(float(mansfield_rs(d.Close, bench.Close).iloc[-1]), 1),
            "Quality": None if q is None or q.QualityScore != q.QualityScore else q.QualityScore,
            "QualityNote": quality.badge_text(q) if q is not None else "",
            "QualityFlags": q.QualityFlags if q is not None else "",
            "PE": f.get("PE"), "ROE%": None if f.get("ROE") is None else round(f.get("ROE") * 100, 1),
            "Eligible": not flags, "Flags": ", ".join(flags),
            "Why": "; ".join(reasons + freasons),
            **_trade_plan(d, cfg),
        })

    allx = pd.DataFrame(rows)
    # Eligible stocks first, then score — so each sector shows its best actionable 5
    allx = allx.sort_values(["Sector", "Eligible", "Score"], ascending=[True, False, False])
    picks = allx.groupby("Sector", group_keys=False).head(settings.per_sector)

    sector_view = allx.groupby("Sector").agg(
        Stocks=("Ticker", "count"), AvgScore=("Score", "mean"),
        Eligible=("Eligible", "sum"), Avg20D=("Chg20D%", "mean"),
        AvgRS=("RS_vs_Nifty%", "mean")).round(1).sort_values("AvgScore", ascending=False)

    try:
        rrg = sector_rrg(prices, bench)
    except Exception:
        rrg = None
    regime.update(breadth_now(prices))
    progress("Done", 1.0)
    return dict(picks=picks.reset_index(drop=True), all=allx.reset_index(drop=True),
                sectors=sector_view, regime=regime, ai=ai_metrics, frames=frames,
                settings=settings, rrg=rrg, quality=qual, missing=sorted(set(tickers) - set(frames)))
