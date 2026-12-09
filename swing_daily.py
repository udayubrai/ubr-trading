"""Daily swing report (run after 15:30 IST). Delivery / CNC only, no intraday.

1. Checks your open positions (positions.csv) and says HOLD / SELL / raise stop-loss.
2. Scans all stocks for today's signals from the *validated* swing strategies (swing_params.json).
3. Gives entry limit, stop-loss, target / exit rule, max holding days and quantity for your capital.

    python swing_daily.py --capital 1000000 --risk-pct 1.25 --max-positions 20 --min-history 0.25
"""
import argparse
import json
import webbrowser
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from charts import trade_chart
from day_report import CSS, _table
from intraday import IST, market_open_now
import journal
import quality
from rotation import breadth_now, latest, rrg_figure, sector_rrg
from swing_engine import (COOLDOWN, EXIT_TEXT, FILTERS, HOLDS, TRAIL_ATR, events, filter_key, plan, prepare, setups,
                          simulate)
from swing_tune import context, load
from universe import SECTORS, to_ticker

ROOT = Path(__file__).parent
PARAMS = ROOT / "swing_params.json"
PORTFOLIO = ROOT / "portfolio_summary.json"
POSITIONS = ROOT / "positions.csv"
POS_COLS = ["Ticker", "Strategy", "EntryDate", "EntryPrice", "Qty", "Stop", "Target", "Exit", "StopATR", "MaxHoldDays"]
SECTOR_OF = {to_ticker(s): sec for sec, names in SECTORS.items() for s in names}


# ------------------------------------------------------------------ open positions
def check_positions(daily, nifty, ctx=None):
    if not POSITIONS.exists():
        pd.DataFrame(columns=POS_COLS).to_csv(POSITIONS, index=False)
        return pd.DataFrame()
    pos = pd.read_csv(POSITIONS)
    if pos.empty:
        return pd.DataFrame()
    out = []
    for _, p in pos.iterrows():
        t = p.Ticker if str(p.Ticker).endswith((".NS", ".BO")) else to_ticker(p.Ticker)
        if t not in daily:
            out.append(dict(Ticker=t, Action="⚠ no price data", Strategy=p.Strategy))
            continue
        d = prepare(daily[t], nifty, ctx)
        since = d[d.index >= pd.Timestamp(p.EntryDate)]
        if since.empty:
            continue
        x = since.iloc[-1]
        days = len(since)
        stop = float(p.Stop)
        before = d[d.index < pd.Timestamp(p.EntryDate)]
        atr0 = float(before.ATR.iloc[-1]) if len(before) else float(x.ATR)
        trail_now = stop
        if p.Exit == "trail":
            trail_now = max(stop, float(since.High.max()) - TRAIL_ATR * atr0)
        risk = float(p.EntryPrice) - stop
        r_now = (x.Close - p.EntryPrice) / risk if risk > 0 else np.nan
        tgt = float(p.Target) if pd.notna(p.Target) else np.nan
        if x.Low <= trail_now or since.Low.min() <= stop:
            act = f"SELL — stop-loss {trail_now:.2f} hit"
        elif np.isfinite(tgt) and since.High.max() >= tgt:
            act = f"SELL — target {tgt:.2f} hit"
        elif p.Exit == "ema21" and x.Close < x.EMA21:
            act = f"SELL at tomorrow's open — closed below EMA21 ({x.EMA21:.2f})"
        elif p.Exit == "ema5" and x.Close > x.EMA5:
            act = f"SELL at tomorrow's open — closed above EMA5 ({x.EMA5:.2f})"
        elif days >= int(p.MaxHoldDays):
            act = f"SELL at tomorrow's open — time exit ({days} days held)"
        elif p.Exit == "trail" and trail_now > stop + 0.01:
            act = f"HOLD — raise stop-loss to {trail_now:.2f}"
        else:
            act = "HOLD"
        out.append(dict(Ticker=t, Strategy=p.Strategy, EntryDate=p.EntryDate, EntryPrice=p.EntryPrice, Qty=p.Qty,
                        Close=round(x.Close, 2), PnLPct=round((x.Close / p.EntryPrice - 1) * 100, 2),
                        PnL=round((x.Close - p.EntryPrice) * p.Qty, 0), R_now=round(r_now, 2),
                        DaysHeld=days, MaxHoldDays=int(p.MaxHoldDays), CurrentStop=round(trail_now, 2),
                        Target=tgt if np.isfinite(tgt) else None, Action=act))
    return pd.DataFrame(out)


# ------------------------------------------------------------------- today's signals
def scan(daily, nifty, strategies, a, ctx=None, qual=None):
    rows, frames = [], {}
    for t, df in daily.items():
        if (df.Close * df.Volume).tail(20).mean() / 1e7 < a.min_turnover:
            continue
        d = prepare(df, nifty, ctx)
        S = setups(d)
        hits = []
        for sid, s in strategies.items():
            p = s["params"]
            mask, base, _ = S[p["setup"]]
            fired = bool(mask.iloc[-1]) and not mask.iloc[-COOLDOWN:-1].fillna(False).any()
            if not fired or not bool(d[f"F_{filter_key(p)}"].iloc[-1]):
                continue
            hits.append((sid, s, float(base.iloc[-1]) if pd.notna(base.iloc[-1]) else np.nan))
        if not hits:
            continue
        frames[t] = d
        ev = events(t, d)
        for sid, s, base in hits:
            p = s["params"]
            pl = plan(d, base, {"stop_atr": p["stop_atr"], "exit": p["exit"], "hold": p["hold"]},
                      a.capital, a.risk_pct)
            # this stock's own history with this exact strategy
            mine = ev[ev.Setup == p["setup"]]
            mine = mine[mine[f"F_{filter_key(p)}"]]
            hist = simulate(mine, d) if len(mine) else pd.DataFrame()
            if len(hist):
                hist = hist[(hist.StopATR == p["stop_atr"]) & (hist.Exit == p["exit"]) & (hist.Hold == p["hold"])]
            sn = len(hist)
            sr = float(hist.NetR.mean()) if sn else np.nan
            score = s["test"]["avgR"] + (0.5 * np.clip(sr, -0.5, 0.5) if sn >= 3 else 0) \
                + (0.05 if d.RS63.iloc[-1] > 0 else 0)
            rows.append(dict(Ticker=t, Sector=SECTOR_OF.get(t, ""), Strategy=sid, Horizon=HOLDS[p["hold"]],
                             Validated=s["validated"], Score=round(score, 3),
                             StrategyTestR=s["test"]["avgR"], StrategyWin=s["test"]["win"],
                             HistoryR=s["train"]["avgR"],
                             StockTrades=sn, StockAvgR=None if not sn else round(sr, 2),
                             RS_vs_Nifty=round(d.RS63.iloc[-1] * 100, 1), RSI=round(d.RSI.iloc[-1], 1),
                             MansfieldRS=round(float(d.MansfieldRS.iloc[-1]), 1),
                             TrendTemplate=bool(d.TrendTemplate.iloc[-1]),
                             Quality=_q(qual, t, "QualityScore"), QualityNote=_qnote(qual, t),
                             QualityFlags=_q(qual, t, "QualityFlags") or "", **pl,
                             Exit=p["exit"], StopATR=p["stop_atr"]))
    sig = pd.DataFrame(rows)
    if sig.empty:
        return sig, frames
    sig = sig.sort_values(["Validated", "Score"], ascending=False)
    return sig, frames


def _q(qual, t, col):
    if qual is None or t not in qual.index:
        return None
    v = qual.at[t, col]
    return None if isinstance(v, float) and np.isnan(v) else v


def _qnote(qual, t):
    return quality.badge_text(qual.loc[t]) if qual is not None and t in qual.index else ""


def pick(sig, open_pos, a):
    """Best strategy per stock, max 2 per sector, up to free slots."""
    if sig.empty:
        return sig
    v = sig[sig.Validated & (sig.Qty > 0) & (sig.HistoryR >= a.min_history)].drop_duplicates("Ticker")
    held = set(open_pos.Ticker) if len(open_pos) else set()
    v = v[~v.Ticker.isin(held)]
    slots = max(0, a.max_positions - len(held))
    v = v.groupby("Sector", group_keys=False).head(2).head(slots).copy()
    # cash budget (same rule as the portfolio backtest): buys never exceed free capital; best-ranked first,
    # later buys are scaled down or dropped. Budgeted at the buy limit (worst-case fill).
    invested = float((open_pos.EntryPrice * open_pos.Qty).sum()) if len(open_pos) and "EntryPrice" in open_pos else 0.0
    cash = max(0.0, a.capital - invested)
    keep = []
    for i, r in v.iterrows():
        q = int(min(r.Qty, cash // r.BuyLimit))
        if q < 1 or q < 0.25 * r.Qty:      # skip slivers; leave the cash for tomorrow
            continue
        cash -= q * r.BuyLimit
        v.loc[i, "Qty"] = q
        v.loc[i, "Capital"] = round(q * r.RefPrice, 0)
        v.loc[i, "RiskINR"] = round(q * (r.RefPrice - r.Stop), 0)
        keep.append(i)
    return v.loc[keep]


# -------------------------------------------------------------------------- report
def build_html(ctx):
    from theme import HORIZON_COLOR, chips, esc, fmt, icon, ladder, page, sc, sector_badge, slug, table
    a, sp, pos, sig, buys = ctx["args"], ctx["params"], ctx["pos"], ctx["sig"], ctx["buys"]
    reg = ctx["regime"]
    strat = pd.DataFrame([dict(Strategy=k, Validated=v["validated"], Filter=filter_key(v["params"]),
                               StopATR=v["params"]["stop_atr"], Exit=v["params"]["exit"],
                               OOS_Trades=v["test"]["n"], AvgNetR=v["test"]["avgR"], WinPct=v["test"]["win"],
                               PF=v["test"]["pf"], AvgDays=v["test"]["days"], AvgRetPct=v["test"]["ret"],
                               PositiveYears=v.get("positive_years"),
                               AllFiltersR=(v.get("test_all_filters") or {}).get("avgR"),
                               Last2Years=", ".join(f"{f['year']}: {f['avgR']:+.2f}R" for f in v.get("folds", [])[-2:]),
                               Rule=v["rule"]) for k, v in sp["strategies"].items()])
    strat = strat.sort_values(["Validated", "AvgNetR"], ascending=False)
    nval = int(strat.Validated.sum())

    vs = [v for v in sp["strategies"].values() if v["validated"] and v.get("folds")]
    cy = max((f["year"] for v in vs for f in v["folds"]), default=None)
    neg = [v for v in vs if v["folds"][-1]["year"] == cy and v["folds"][-1]["avgR"] < 0]
    health = (f'<div class="banner">⚠️ <b>Strategy health:</b> {len(neg)} of {len(vs)} validated strategies are losing money '
              f'in {cy} so far. They earn most in trending years and give some back in choppy ones (as in 2022). Until this '
              f'recovers, <b>halve your risk per trade</b> (<code style="white-space:nowrap">--risk-pct {a.risk_pct / 2:g}</code>) and favour strategies with the '
              f'best recent years.</div>') if vs and len(neg) > len(vs) / 2 else ""
    regime_col = {"Uptrend": "#15803d", "Downtrend": "#b91c1c"}.get(reg, "#d97706")

    # ---- action steps
    sells = pos[pos.Action.str.startswith("SELL")] if len(pos) else pos
    raises = pos[pos.Action.str.contains("raise")] if len(pos) else pos
    step_html = [
        ("#b91c1c", "Sell", (", ".join(f"<b>{esc(r.Ticker)}</b>" for _, r in sells.iterrows()) + " at tomorrow's open, or "
                             "check that your GTT already filled") if len(sells) else
         ("Nothing to sell today." if len(pos) else "No open positions recorded in positions.csv.")),
        ("#d97706", "Raise stop-losses", ", ".join(f"<b>{esc(r.Ticker)}</b> → ₹{r.CurrentStop}" for _, r in raises.iterrows())
         if len(raises) else "No stop-loss changes today."),
        ("#15803d", "Buy tomorrow", (f"{len(buys)} limit orders at the 09:15 open. Skip any stock that opens above its buy limit.")
         if len(buys) else "No validated signals today. Cash is a position."),
        ("#1d4ed8", "Protect & log", "As each buy fills, place a GTT stop-loss and target on Kite, then add the row to positions.csv."),
    ]
    steps = "".join(f'<div class="step" style="--kc:{c}"><h4>{t}</h4><p>{d}</p></div>' for c, t, d in step_html)

    # ---- buy cards
    def qtag(r):
        out = ""
        if r.get("TrendTemplate"):
            out += '<span class="tag" style="--tc:#be185d">⭐ Minervini template</span>'
        if r.get("Quality") is not None:
            qv = float(r.Quality)
            col = "#15803d" if qv >= 70 else "#d97706" if qv >= 50 else "#b91c1c"
            out += f'<span class="tag" style="--tc:{col}" title="{esc(r.QualityNote)}">🏛 Quality {qv:.0f}</span>'
        if r.get("QualityFlags"):
            out += f'<span class="tag" style="--tc:#b91c1c" title="{esc(r.QualityFlags)}">⚠ {esc(r.QualityFlags.split(";")[0])}</span>'
        return out
    figs, cards = {}, []
    for i, (_, r) in enumerate(buys.iterrows()):
        fid = f"g{i}"
        t2 = round(r.RefPrice + 3 * (r.RefPrice - r.Stop), 2)
        row = {"Entry": r.RefPrice, "StopLoss": r.Stop, "Target1": r.Target if pd.notna(r.Target) else r.Ref2R, "Target2": t2}
        figs[fid] = json.loads(trade_chart(ctx["frames"][r.Ticker], row).to_json())
        hz = r.Horizon.split(" ")[0]
        setup = r.Strategy.split(" | ")[0]
        stock_hist = (f"{r.StockTrades} past trades, avg {r.StockAvgR:+.2f}R" if r.StockTrades else "no past trades")
        cards.append(f"""<div class="card" style="--sc:{sc(r.Sector)}" data-sector="{slug(r.Sector)}"
data-search="{esc(f'{r.Ticker} {r.Sector} {r.Strategy}').lower()}"><div class="top"></div><div class="body">
<div class="row1"><div class="tick">{esc(r.Ticker.replace('.NS', ''))}</div>
<div class="px" style="text-align:right;white-space:nowrap">Buy ≤ <b>₹{fmt(r.BuyLimit)}</b></div></div>
<div class="row1" style="align-items:center">{sector_badge(r.Sector)}
<span class="px" style="white-space:nowrap">Qty <b>{r.Qty}</b> · ₹{r.Capital:,.0f}</span></div>
<div class="tags"><span class="tag" style="--tc:#0f766e">{esc(setup)}</span>
<span class="tag" style="--tc:{HORIZON_COLOR.get(hz, '#475569')}">⏱ {esc(r.Horizon)}</span>
<span class="tag" style="--tc:#15803d">+{r.StrategyTestR:.2f}R/trade</span>{qtag(r)}</div>
{ladder(r.RefPrice, r.Stop, r.Target if pd.notna(r.Target) else None, None, entry_label="Ref close")}
<div class="foot"><span>Risk ₹{r.RiskINR:,.0f} ({r.StopPct}%) · max {r.MaxHoldDays} days</span><span>{esc(stock_hist)}</span></div>
<p class="muted" style="margin:0;font-size:12px">{esc(r.ExitRule)}</p>
<p class="muted" style="margin:0;font-size:12px">{esc(r.QualityNote)}</p>
<div class="foot"><span>RS vs NIFTY {r.RS_vs_Nifty:+.1f}% · Mansfield {r.MansfieldRS:+.1f} · RSI {r.RSI}</span>
<button class="btn" data-chart="{fid}" data-title="{esc(r.Ticker)} · {esc(r.Strategy)}">📈 Chart</button></div>
</div></div>""")

    counts = sorted({(s, int((sig.Sector == s).sum())) for s in sig.Sector.unique()}, key=lambda x: -x[1]) if len(sig) else []
    sig_cols = ["Ticker", "Strategy", "Sector", "Validated", "Score", "RefPrice", "BuyLimit", "Stop", "Target",
                "MaxHoldDays", "Qty", "StrategyTestR", "StockAvgR", "RS_vs_Nifty", "MansfieldRS", "Quality",
                "QualityFlags", "RSI"]
    pos_cols = ["Ticker", "Strategy", "Action", "EntryDate", "EntryPrice", "Qty", "Close", "PnLPct", "PnL", "R_now",
                "DaysHeld", "MaxHoldDays", "CurrentStop", "Target"]
    pos_html = (table(pos[pos_cols], pos_cols, pill_col="Action", signed=("PnLPct", "PnL", "R_now")) if len(pos) else
                '<div class="banner ok">positions.csv is empty. After a buy fills, copy its row from '
                f'reports/swing_orders_{ctx["asof"]}.csv and fill in the real date and price.</div>')
    extra = _extra_sections(ctx, figs)
    body = f"""
<div class="kpis">
<div class="kpi" style="--kc:{regime_col}"><span>NIFTY regime</span><b>{reg}</b><small>data up to {ctx['asof']}</small></div>
<div class="kpi" style="--kc:#15803d"><span>New buys</span><b>{len(buys)}</b><small>of {int(sig.Validated.sum()) if len(sig) else 0} validated signals</small></div>
<div class="kpi" style="--kc:#d97706"><span>Open positions</span><b>{len(pos)}</b><small>{len(sells)} to sell · {len(raises)} stop raises</small></div>
<div class="kpi" style="--kc:#7c3aed"><span>Validated strategies</span><b>{nval} / {len(strat)}</b><small>10-year walk-forward after costs</small></div>
<div class="kpi" style="--kc:#0e7490"><span>Risk per trade</span><b>{a.risk_pct}%</b><small>₹{a.capital * a.risk_pct / 100:,.0f} of ₹{a.capital:,.0f}</small></div>
</div>{extra["market"]}{health}
<section><h2>Today's plan</h2><div class="steps">{steps}</div></section>
<section><h2>📌 Open positions</h2>{pos_html}</section>
{chips(counts, "Search ticker, sector or strategy…")}
<section data-sector-section><h2>🟢 New buys for tomorrow <small>best validated strategy per stock · max 2 per sector ·
sized so a stop-out costs {a.risk_pct}% of capital</small></h2>
{'<div class="grid">' + ''.join(cards) + '</div>' if cards else '<div class="banner">No validated buy signals today.</div>'}</section>
<section data-sector-section><h2>All signals today <small>faded rows come from strategies that are not validated: watch only</small></h2>
{table(sig, sig_cols, sector_col="Sector", fade=lambda r: not r.Validated, signed=("StrategyTestR", "StockAvgR", "RS_vs_Nifty")) if len(sig) else '<p>None.</p>'}</section>
<section><h2>🧪 Strategy scoreboard <small>each year from {sp['test'][0]} to {sp['test'][1]} traded with settings tuned only on earlier years</small></h2>
<p class="muted">AvgNetR = average profit per trade in R (1R = amount risked) after STT, stamp duty, exchange, SEBI, GST, DP charges and slippage.
Validated = ≥ {sp['rules']['min_test_avgR']}R per trade, PF ≥ {sp['rules']['min_test_pf']}, ≥ {sp['rules']['min_test']} trades and
profitable in ≥ {sp['rules'].get('min_positive_years', 0.6):.0%} of test years. Results are per trade on today's stock list, so survivorship bias makes them optimistic.</p>
{table(strat, list(strat.columns), fade=lambda r: not r.Validated, signed=("AvgNetR", "AvgRetPct", "AllFiltersR"))}
<p class="muted">Filter = market filter the strategy trades under (any / NIFTY uptrend). AllFiltersR = the same walk-forward when it
could also choose breadth, India VIX or all-three filters: those choices lowered results overall, so they are shown as context only.</p></section>
{extra["rotation"]}{extra["journal"]}{extra["portfolio"]}"""
    sub = (f"Delivery trades held days to months · capital ₹{a.capital:,.0f} · risk {a.risk_pct}% per trade · "
           f"max {a.max_positions} positions · generated {datetime.now(IST):%d %b %Y %H:%M} IST")
    return page(f"Daily swing plan · {ctx['asof']}", "Daily swing report", sub, body, figs)


def _extra_sections(ctx, figs) -> dict:
    """Market health tiles, sector rotation chart, journal stats and portfolio backtest summary."""
    from theme import esc, fmt, icon, sc, table
    out = dict(market="", rotation="", journal="", portfolio="")
    m = ctx.get("market") or {}
    if m:
        b200, vix = m.get("above200"), m.get("vix")
        bcol = "#15803d" if (b200 or 0) >= 60 else "#d97706" if (b200 or 0) >= 40 else "#b91c1c"
        vcol = "#15803d" if vix is not None and vix < 16 else "#d97706" if vix is not None and vix < 20 else "#b91c1c"
        hl = m.get("new_highs", 0) - m.get("new_lows", 0)
        out["market"] = f"""<div class="kpis">
<div class="kpi" style="--kc:{bcol}"><span>Breadth · above 200-DMA</span><b>{fmt(b200, 0)}%</b><small>{fmt(m.get('above50'), 0)}% above 50-DMA · {m.get('stocks')} stocks</small></div>
<div class="kpi" style="--kc:{vcol}"><span>India VIX</span><b>{fmt(vix, 1)}</b><small>{'calm' if vix and vix < 16 else 'normal' if vix and vix < 20 else 'stressed — size down'}</small></div>
<div class="kpi" style="--kc:{'#15803d' if hl >= 0 else '#b91c1c'}"><span>52-week highs vs lows</span><b>{m.get('new_highs')} / {m.get('new_lows')}</b><small>net {hl:+d} today</small></div>
</div>"""
    rrg = ctx.get("rrg")
    if rrg is not None and len(rrg):
        import json as _j
        figs["rrg"] = _j.loads(rrg_figure(rrg).to_json())
        lt = latest(rrg)
        order = {"Leading": 0, "Improving": 1, "Weakening": 2, "Lagging": 3}
        lt = lt.assign(o=lt.Quadrant.map(order)).sort_values(["o", "RSR"], ascending=[True, False])
        qcol = {"Leading": "#15803d", "Improving": "#1d4ed8", "Weakening": "#d97706", "Lagging": "#b91c1c"}
        tiles = "".join(f'<span class="tag" style="--tc:{qcol[r.Quadrant]}">{icon(n)} {esc(n)} · {r.Quadrant}</span>'
                        for n, r in lt.iterrows())
        out["rotation"] = f"""<section><h2>🔄 Sector rotation <small>last 5 weeks vs NIFTY · big dot = this week · sectors
usually move clockwise: Improving → Leading → Weakening → Lagging</small></h2><div class="tags">{tiles}</div>
<div class="ichart tall" data-fig="rrg"></div></section>"""
    j = ctx.get("journal")
    if j is not None and len(j):
        st = journal.stats(j)
        k = "".join(f'<div class="kpi" style="--kc:{c}"><span>{lab}</span><b>{v}</b></div>' for lab, v, c in [
            ("Closed trades", st["Trades"], "#1d4ed8"), ("Win rate", f'{st["WinPct"]}%', "#15803d"),
            ("Avg R", f'{st["AvgR"]:+}', "#7c3aed"), ("Net P&L", f'₹{st["NetPnL"]:,.0f}', "#0e7490"),
            ("Expectancy / trade", f'₹{st["Expectancy"]:,.0f}', "#d97706"),
            ("Half-Kelly risk", f'{st["HalfKellyPct"]}%' if st["HalfKellyPct"] == st["HalfKellyPct"] else "after 30 trades", "#be185d")])
        bs = journal.by_strategy(j)
        last = j.sort_values("ExitDate").tail(10).iloc[::-1].assign(ExitDate=lambda x: x.ExitDate.dt.date)
        out["journal"] = f"""<section><h2>📒 Your trade journal <small>from journal.csv · record a sale with
<code>python journal.py close TICKER PRICE</code></small></h2><div class="kpis">{k}</div>
{table(bs, list(bs.columns), signed=("AvgR", "NetPnL"))}
{table(last, ["Ticker", "Strategy", "ExitDate", "EntryPrice", "ExitPrice", "Qty", "NetPnL", "R", "Days", "Note"], signed=("NetPnL", "R"))}</section>"""
    else:
        out["journal"] = ('<section><h2>📒 Your trade journal</h2><div class="banner ok">No closed trades yet. When you sell, run '
                          '<code>python journal.py close TICKER PRICE</code> (or double-click <b>Close a Trade.bat</b>): it moves the row '
                          'from positions.csv to journal.csv and your real win rate, R and P&amp;L appear here.</div></section>')
    pf = ctx.get("portfolio")
    if pf:
        P, N = pf["portfolio"], pf["nifty"]
        out["portfolio"] = f"""<section><h2>🏦 Whole-system backtest <small>{pf['start']} → {pf['end']}, out-of-sample, one account,
max {pf['max_positions']} positions, {pf['risk_pct']}% risk · <a href="portfolio_backtest.html">open full report</a></small></h2>
<div class="kpis">
<div class="kpi" style="--kc:#7c3aed"><span>CAGR</span><b>{P['CAGR']:.1f}%</b><small>NIFTY {N['CAGR']:.1f}%</small></div>
<div class="kpi" style="--kc:#dc2626"><span>Max drawdown</span><b>{P['MaxDD']:.1f}%</b><small>NIFTY {N['MaxDD']:.1f}%</small></div>
<div class="kpi" style="--kc:#0e7490"><span>Sharpe</span><b>{P['Sharpe']:.2f}</b><small>NIFTY {N['Sharpe']:.2f}</small></div>
<div class="kpi" style="--kc:#15803d"><span>Sortino</span><b>{P['Sortino']:.2f}</b><small>NIFTY {N['Sortino']:.2f}</small></div>
<div class="kpi" style="--kc:#d97706"><span>Calmar</span><b>{P['Calmar']:.2f}</b><small>NIFTY {N['Calmar']:.2f}</small></div>
</div><p class="muted">Survivorship bias (today's stock list) makes this optimistic. Re-run with <code>python portfolio.py</code> after re-tuning.</p></section>"""
    return out


def html_escape(s):
    import html
    return html.escape(str(s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--risk-pct", type=float, default=1.25)
    ap.add_argument("--max-positions", type=int, default=20)
    ap.add_argument("--min-turnover", type=float, default=10.0, help="20-day avg traded value, ₹ crore")
    ap.add_argument("--min-history", type=float, default=0.25,
                    help="only buy strategies whose 10-year avg net R per trade is at least this (e.g. 0.25)")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    if not PARAMS.exists():
        raise SystemExit("swing_params.json not found. Run: python swing_tune.py")
    sp = json.loads(PARAMS.read_text())

    print("[1/4] Daily prices…")
    daily, nifty = load()
    today = datetime.now(IST).date()
    if market_open_now():   # use completed candles only
        daily = {t: df[df.index.date < today] for t, df in daily.items()}
        nifty = nifty[nifty.index.date < today]
    asof = nifty.index[-1].date()

    ctx_m = context(daily, nifty)
    print("[2/4] Checking open positions…")
    pos = check_positions(daily, nifty, ctx_m)
    print("[3/4] Scanning today's signals + quality checks…")
    try:
        qual = quality.analyse(list(daily), SECTOR_OF)
    except Exception as e:          # statements are optional context, never block the report
        print("  quality scores unavailable:", e)
        qual = None
    sig, frames = scan(daily, nifty, sp["strategies"], a, ctx_m, qual)
    buys = pick(sig, pos, a)
    nd = prepare(nifty, nifty)
    x = nd.iloc[-1]
    regime = ("Uptrend" if x.Close > x.EMA50 > x.EMA200 else
              "Downtrend" if x.Close < x.EMA50 < x.EMA200 else "Sideways")

    print("[4/4] Writing report…")
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    base = out / f"swing_daily_{asof}"
    market = dict(breadth_now(daily), vix=float(ctx_m.VIX.dropna().iloc[-1]) if ctx_m.VIX.notna().any() else None)
    try:
        rrg = sector_rrg(daily, nifty)
    except Exception:
        rrg = None
    ctx = dict(args=a, params=sp, pos=pos, sig=sig, buys=buys, frames=frames, regime=regime, asof=asof,
               market=market, rrg=rrg, journal=journal.load(),
               portfolio=json.loads(PORTFOLIO.read_text()) if PORTFOLIO.exists() else None)
    base.with_suffix(".html").write_text(build_html(ctx), encoding="utf-8")
    with pd.ExcelWriter(base.with_suffix(".xlsx"), engine="openpyxl") as xw:
        buys.to_excel(xw, sheet_name="New buys", index=False)
        (pos if len(pos) else pd.DataFrame(columns=POS_COLS)).to_excel(xw, sheet_name="Open positions", index=False)
        sig.to_excel(xw, sheet_name="All signals", index=False)
    if len(buys):
        orders = pd.DataFrame({"Ticker": buys.Ticker, "Strategy": buys.Strategy, "EntryDate": "<fill date>",
                               "EntryPrice": "<fill price>", "Qty": buys.Qty, "Stop": buys.Stop,
                               "Target": buys.Target, "Exit": buys.Exit, "StopATR": buys.StopATR,
                               "MaxHoldDays": buys.MaxHoldDays})
        orders.to_csv(out / f"swing_orders_{asof}.csv", index=False)

    pd.set_option("display.width", 220)
    print(f"\nNIFTY regime: {regime} · data as of {asof}")
    if len(pos):
        print("\nOPEN POSITIONS\n" + pos[["Ticker", "Close", "PnLPct", "CurrentStop", "Action"]].to_string(index=False))
    if len(buys):
        print("\nNEW BUYS\n" + buys[["Ticker", "Strategy", "RefPrice", "BuyLimit", "Stop", "Target", "MaxHoldDays",
                                     "Qty"]].to_string(index=False))
    else:
        print("\nNo validated buy signals today.")
    print(f"\nAll signals: {len(sig)} · Dashboard: {base.with_suffix('.html')}")
    if not a.no_open:
        webbrowser.open(base.with_suffix(".html").resolve().as_uri())


if __name__ == "__main__":
    main()
