"""Paper-trading replay: what the daily swing system would have done over the last N months with a fixed quantity.

Rules are the live ones, applied without hindsight:
  * strategy settings for each year come from the walk-forward (swing_params.json → folds), i.e. chosen only
    from earlier years; a strategy is traded only if it averaged ≥ --min-history R on those earlier years
  * signal at the close → buy at next day's open, skipped if the open is more than 1 ATR above the signal close
  * same stop-loss / target / EMA / trailing / time exits as the backtest; stop is checked before target
  * one position per stock, max 2 new buys per sector per day, max --max-positions open, best history first
  * fixed --qty shares per trade (default 2); delivery charges on every round trip (STT, stamp, exchange,
    SEBI, GST, DP charge ₹15.93 per sell, 5 bps slippage each side; brokerage ₹0 as on Zerodha delivery)
  * trades still open today are marked at today's close (unrealised)

Quality score (Piotroski/Altman/Beneish…) is today's value, so the "quality only" view has some hindsight.

    python paper_trade.py --months 12 --qty 2
"""
import argparse
import json
import webbrowser
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import quality
from swing_engine import (CHASE_ATR, EXIT_TEXT, FILTERS, TRAIL_ATR, delivery_costs, events, initial_stop,
                          prepare)
from swing_tune import context, load
from universe import SECTORS, to_ticker

ROOT = Path(__file__).parent
PARAMS = ROOT / "swing_params.json"
SECTOR_OF = {to_ticker(s): sec for sec, names in SECTORS.items() for s in names}


def fold_plan(sp: dict, min_hist: float) -> dict:
    """(setup, hold, year) -> settings chosen from earlier years only."""
    plan = {}
    for sid, s in sp["strategies"].items():
        p = s["params"]
        for f in s.get("folds", []):
            if f.get("trainR", -1) >= min_hist:
                mkt, k, ex = f["combo"]
                plan[(p["setup"], p["hold"], f["year"])] = dict(Strategy=sid, Mkt=mkt, StopATR=float(k), Exit=ex,
                                                                Hold=p["hold"], TrainR=f["trainR"])
    return plan


def walk(d: pd.DataFrame, i: int, base: float, p: dict):
    """Replays one trade bar by bar. Returns dict or None if the entry was skipped."""
    n = len(d)
    j = i + 1
    if j >= n:
        return None
    O, H, L, C = d.Open.values, d.High.values, d.Low.values, d.Close.values
    atr = float(d.ATR.values[i])
    entry = float(O[j])
    if entry > C[i] + CHASE_ATR * atr:
        return None
    stop0 = float(initial_stop(np.array([entry]), np.array([base]), np.array([atr]), p["StopATR"])[0])
    risk = entry - stop0
    if risk <= 0:
        return None
    tgt = entry + (2 if p["Exit"] == "2R" else 3) * risk if p["Exit"] in ("2R", "3R") else np.nan
    stop, hh = stop0, -np.inf
    for k in range(j, min(j + p["Hold"], n)):
        if p["Exit"] == "trail" and k > j:
            stop = max(stop, hh - TRAIL_ATR * atr)
        hh = max(hh, H[k])
        if L[k] <= stop:
            return dict(entry=entry, stop0=stop0, target=tgt, exit_i=k, exit_px=min(stop, O[k]), why="Stop-loss")
        if np.isfinite(tgt) and H[k] >= tgt:
            return dict(entry=entry, stop0=stop0, target=tgt, exit_i=k, exit_px=max(tgt, O[k]), why="Target")
        if p["Exit"] == "ema21" and C[k] < d.EMA21.values[k]:
            return dict(entry=entry, stop0=stop0, target=tgt, exit_i=k, exit_px=C[k], why="Closed below EMA21")
        if p["Exit"] == "ema5" and C[k] > d.EMA5.values[k]:
            return dict(entry=entry, stop0=stop0, target=tgt, exit_i=k, exit_px=C[k], why="Closed above EMA5")
        if k == j + p["Hold"] - 1:
            return dict(entry=entry, stop0=stop0, target=tgt, exit_i=k, exit_px=C[k], why="Time exit")
    return dict(entry=entry, stop0=stop0, target=tgt, exit_i=None, exit_px=float(C[-1]), why="OPEN", stop_now=stop)


def candidates(daily, nifty, ctx, plan, start):
    rows = []
    for t, df in daily.items():
        d = prepare(df, nifty, ctx)
        ev = events(t, d)
        if not len(ev):
            continue
        ev = ev[ev.Date >= start]
        for _, e in ev.iterrows():
            for hold in (10, 30, 60):
                p = plan.get((e.Setup, hold, e.Date.year))
                if p is None or not bool(e[f"F_{p['Mkt']}"]):
                    continue
                w = walk(d, int(e.i), float(e.Base), p)
                if w is None:
                    continue
                rows.append(dict(Ticker=t, Sector=SECTOR_OF.get(t, ""), Setup=e.Setup, **p, Signal=e.Date,
                                 EntryDate=d.index[int(e.i) + 1],
                                 ExitDate=d.index[w["exit_i"]] if w["exit_i"] is not None else pd.NaT, **w))
    return pd.DataFrame(rows)


def run(c: pd.DataFrame, qty: int, max_pos: int, last_day):
    """Daily selection with the live constraints. Returns the ledger of taken trades."""
    c = c.sort_values(["EntryDate", "TrainR"], ascending=[True, False])
    taken, open_ = [], []
    for day, g in c.groupby("EntryDate"):
        open_ = [o for o in open_ if pd.isna(o["ExitDate"]) or o["ExitDate"] >= day]
        per_sector = {}
        for _, r in g.drop_duplicates("Ticker").iterrows():
            if len(open_) >= max_pos or any(o["Ticker"] == r.Ticker for o in open_):
                continue
            if per_sector.get(r.Sector, 0) >= 2:
                continue
            per_sector[r.Sector] = per_sector.get(r.Sector, 0) + 1
            row = r.to_dict()
            open_.append(row)
            taken.append(row)
    L = pd.DataFrame(taken)
    L["Qty"] = qty
    L["BuyValue"] = L.entry * qty
    L["SellValue"] = L.exit_px * qty
    L["GrossPnL"] = L.SellValue - L.BuyValue
    buy_side = lambda b: (0.001 + 0.00015 + 0.0005 + 0.0000307 * 1.18) * b * qty   # STT, stamp, slippage, exch+SEBI+GST
    L["Charges"] = [float(delivery_costs(b, s_, qty)) if w != "OPEN" else buy_side(b)
                    for b, s_, w in zip(L.entry, L.exit_px, L.why)]
    L["NetPnL"] = L.GrossPnL - L.Charges
    L["R"] = L.NetPnL / ((L.entry - L.stop0) * qty)
    L["ReturnPct"] = (L.exit_px / L.entry - 1) * 100
    L["Days"] = [np.busday_count(a.date(), (b if pd.notna(b) else last_day).date()) for a, b in zip(L.EntryDate, L.ExitDate)]
    L["Status"] = np.where(L.why == "OPEN", "Open", "Closed")
    return L


def capital_curve(L: pd.DataFrame, closes: pd.DataFrame, start, end) -> pd.DataFrame:
    days = closes.index[(closes.index >= start) & (closes.index <= end)]
    out = []
    for day in days:
        held = L[(L.EntryDate <= day) & (L.ExitDate.isna() | (L.ExitDate > day))]
        cost = float((held.entry * held.Qty).sum())
        mv = float(sum(closes.at[day, t] * q for t, q in zip(held.Ticker, held.Qty)))
        done = L[L.ExitDate.notna() & (L.ExitDate <= day)]
        out.append(dict(Date=day, Positions=len(held), Invested=cost, MarketValue=mv,
                        Realised=float(done.NetPnL.sum()), Unrealised=mv - cost))
    cc = pd.DataFrame(out).set_index("Date")
    cc["TotalPnL"] = cc.Realised + cc.Unrealised
    return cc


def build_html(L, Q, cc, a, start, end) -> str:
    import plotly.graph_objects as go
    from theme import esc, fmt, page, sector_badge, table
    closed, open_ = L[L.Status == "Closed"], L[L.Status == "Open"]
    peak = cc.Invested.max()
    real, unreal = closed.NetPnL.sum(), (open_.SellValue - open_.BuyValue).sum() - open_.Charges.sum()
    total = real + unreal
    fig = go.Figure()
    fig.add_scatter(x=cc.index, y=cc.TotalPnL, name="Total P&L (₹)", line=dict(color="#7c3aed", width=2.5))
    fig.add_scatter(x=cc.index, y=cc.Realised, name="Booked P&L (₹)", line=dict(color="#15803d", dash="dot"))
    fig.add_bar(x=cc.index, y=cc.Invested, name="Money in shares (₹)", marker_color="rgba(14,116,144,.25)", yaxis="y2")
    fig.update_layout(height=420, margin=dict(l=50, r=50, t=10, b=30), template="plotly_white", hovermode="x unified",
                      legend=dict(orientation="h", y=1.1), yaxis=dict(title="P&L ₹"),
                      yaxis2=dict(title="Invested ₹", overlaying="y", side="right", showgrid=False))
    figs = {"pnl": json.loads(fig.to_json())}

    def kpi(lab, v, sub, col):
        return f'<div class="kpi" style="--kc:{col}"><span>{lab}</span><b>{v}</b><small>{sub}</small></div>'
    wins = closed[closed.NetPnL > 0]
    k = "".join([
        kpi("Net profit / loss", f"₹{total:+,.0f}", f"booked ₹{real:+,.0f} · open ₹{unreal:+,.0f}",
            "#15803d" if total >= 0 else "#b91c1c"),
        kpi("Return on money used", f"{total / peak * 100:+.1f}%", f"peak ₹{peak:,.0f} in shares at once", "#7c3aed"),
        kpi("Trades", f"{len(L)}", f"{len(closed)} closed · {len(open_)} still open", "#1d4ed8"),
        kpi("Win rate (closed)", f"{len(wins) / max(len(closed), 1) * 100:.0f}%",
            f"avg {closed.R.mean():+.2f}R per trade", "#0e7490"),
        kpi("Charges paid", f"₹{L.Charges.sum():,.0f}", f"{L.Charges.sum() / max(L.GrossPnL.abs().sum(), 1) * 100:.0f}% of gross moves",
            "#d97706"),
    ])
    # balance sheet
    bs = pd.DataFrame([
        ("Total bought (all buys)", L.BuyValue.sum()),
        ("Total sold (closed trades)", closed.SellValue.sum()),
        ("Gross profit on closed trades", closed.GrossPnL.sum()),
        ("Charges on closed trades (STT, stamp, exchange, SEBI, GST, DP, slippage)", -closed.Charges.sum()),
        ("Booked (realised) net P&L", real),
        ("Open positions: cost", open_.BuyValue.sum()),
        ("Open positions: value at today's close", open_.SellValue.sum()),
        ("Open positions: unrealised P&L after buy charges", unreal),
        ("TOTAL NET P&L", total),
        ("Peak money needed in shares at one time", peak),
        ("Average money in shares", cc.Invested.mean()),
    ], columns=["Item", "Amount ₹"])
    mon = closed.groupby(closed.ExitDate.dt.to_period("M")).agg(Trades=("NetPnL", "size"), Wins=("NetPnL", lambda x: int((x > 0).sum())),
                                                               GrossPnL=("GrossPnL", "sum"), Charges=("Charges", "sum"),
                                                               NetPnL=("NetPnL", "sum")).round(0)
    mon["Cumulative"] = mon.NetPnL.cumsum()
    mon.index = mon.index.strftime("%b %Y")
    mon = mon.reset_index(names="Month (sold)")
    strat = L.groupby("Strategy").agg(Trades=("NetPnL", "size"), WinPct=("NetPnL", lambda x: (x > 0).mean() * 100),
                                      AvgR=("R", "mean"), NetPnL=("NetPnL", "sum")).round(2).sort_values("NetPnL", ascending=False).reset_index()
    sec = L.groupby("Sector").agg(Trades=("NetPnL", "size"), NetPnL=("NetPnL", "sum")).round(0).sort_values("NetPnL", ascending=False).reset_index()
    why = closed.groupby("why").agg(Trades=("NetPnL", "size"), NetPnL=("NetPnL", "sum"), AvgPct=("ReturnPct", "mean")).round(1).reset_index().rename(columns={"why": "Exit reason"})

    def ledger(df):
        x = df.copy()
        for c in ("Signal", "EntryDate", "ExitDate"):
            x[c] = x[c].dt.strftime("%d %b %y").fillna("—")
        x = x.rename(columns={"entry": "BuyPrice", "exit_px": "SellPrice", "stop0": "StopLoss", "target": "Target", "why": "Exit"})
        x["Quality"] = x.Quality.round(0)
        cols = ["Ticker", "Sector", "Strategy", "Signal", "EntryDate", "BuyPrice", "Qty", "StopLoss", "Target", "ExitDate",
                "SellPrice", "Exit", "Days", "BuyValue", "SellValue", "GrossPnL", "Charges", "NetPnL", "ReturnPct", "R", "Quality"]
        return table(x[cols].round(2), cols, sector_col="Sector", signed=("GrossPnL", "NetPnL", "ReturnPct", "R"))

    qline = ""
    if Q is not None and len(Q):
        qc = Q[Q.Status == "Closed"]
        qt = qc.NetPnL.sum() + (Q[Q.Status == "Open"].SellValue - Q[Q.Status == "Open"].BuyValue).sum() - Q[Q.Status == "Open"].Charges.sum()
        qline = (f'<section><h2>🏛 Quality-only version <small>same rules, but only stocks with Quality ≥ {a.min_quality:g} and no red flag'
                 f'</small></h2><div class="kpis">'
                 + kpi("Net P&L", f"₹{qt:+,.0f}", f"{len(Q)} trades", "#15803d" if qt >= 0 else "#b91c1c")
                 + kpi("Win rate (closed)", f"{(qc.NetPnL > 0).mean() * 100:.0f}%", f"avg {qc.R.mean():+.2f}R", "#0e7490")
                 + '</div><p class="muted">Quality scores are today\'s values applied to the past year, so this view has some hindsight.</p></section>')
    body = f"""<div class="kpis">{k}</div>
<div class="banner">Paper trade {start:%d %b %Y} → {end:%d %b %Y} · {a.qty} shares per pick · every buy the daily swing system would have
signalled (strategy settings chosen only from earlier years, history ≥ {a.min_history}R, max 2 per sector a day, max {a.max_positions} open).
Buys at the next day's open, sells at the stop / target / rule / time exit. Delivery charges included; brokerage ₹0 (Zerodha delivery).
<b>Simulation, not real trades: real fills, gaps and slippage will differ.</b></div>
<section><h2>📈 Profit & loss over the year</h2><div class="ichart" data-fig="pnl"></div></section>
<section><h2>🧾 Balance sheet</h2>{table(bs, list(bs.columns), signed=("Amount ₹",), nd=0)}</section>
<section><h2>📅 Month by month <small>closed trades, by month sold</small></h2>{table(mon, list(mon.columns), signed=("GrossPnL", "NetPnL", "Cumulative"), nd=0)}</section>
{qline}
<section><h2>🟢 Open positions today <small>marked at the last close</small></h2>{ledger(open_) if len(open_) else '<p>None.</p>'}</section>
<section><h2>📒 Complete trade ledger <small>{len(closed)} closed trades, newest first</small></h2>{ledger(closed.sort_values("EntryDate", ascending=False))}</section>
<section><h2>By exit reason</h2>{table(why, list(why.columns), signed=("NetPnL", "AvgPct"))}</section>
<section><h2>By strategy</h2>{table(strat, list(strat.columns), signed=("AvgR", "NetPnL"))}</section>
<section><h2>By sector</h2>{table(sec, list(sec.columns), sector_col="Sector", signed=("NetPnL",), nd=0)}</section>"""
    return page(f"Paper trading · last {a.months} months · {a.qty} shares per pick", "Paper trading",
                esc(f"generated {datetime.now():%d %b %Y %H:%M}"), body, figs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=12)
    ap.add_argument("--qty", type=int, default=2)
    ap.add_argument("--min-history", type=float, default=0.25)
    ap.add_argument("--max-positions", type=int, default=20)
    ap.add_argument("--min-quality", type=float, default=70)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    sp = json.loads(PARAMS.read_text())
    plan = fold_plan(sp, a.min_history)
    print("[1/4] Prices…")
    daily, nifty = load(period="3y")
    ctx = context(daily, nifty, period="3y")
    end = nifty.index[-1]
    start = end - pd.DateOffset(months=a.months)
    print("[2/4] Replaying signals…")
    c = candidates(daily, nifty, ctx, plan, start)
    print(f"[3/4] Picking trades ({len(c)} candidate signals)…")
    L = run(c, a.qty, a.max_positions, end)
    try:
        q = quality.analyse(list(daily), SECTOR_OF)
        L["Quality"] = L.Ticker.map(q.QualityScore)
        L["QualityFlags"] = L.Ticker.map(q.QualityFlags).fillna("")
        Q = L[(L.Quality >= a.min_quality) & (L.QualityFlags == "")]
    except Exception:
        L["Quality"], L["QualityFlags"], Q = np.nan, "", None
    closes = pd.DataFrame({t: df.Close for t, df in daily.items()}).reindex(nifty.index).ffill()
    cc = capital_curve(L, closes, start, end)
    print("[4/4] Writing report…")
    out = ROOT / "reports"
    html = out / f"paper_trade_{end.date()}.html"
    html.write_text(build_html(L, Q, cc, a, start, end), encoding="utf-8")
    L.to_csv(out / f"paper_trade_{end.date()}.csv", index=False)
    closed, op = L[L.Status == "Closed"], L[L.Status == "Open"]
    unreal = (op.SellValue - op.BuyValue).sum() - op.Charges.sum()
    print(f"\n{start.date()} → {end.date()} · {len(L)} trades ({len(closed)} closed, {len(op)} open)")
    print(f"Booked ₹{closed.NetPnL.sum():+,.0f} · open ₹{unreal:+,.0f} · total ₹{closed.NetPnL.sum() + unreal:+,.0f}"
          f" · charges ₹{L.Charges.sum():,.0f} · peak invested ₹{cc.Invested.max():,.0f}")
    print(f"Win rate {(closed.NetPnL > 0).mean() * 100:.0f}% · avg {closed.R.mean():+.2f}R\n→ {html}")
    if not a.no_open:
        webbrowser.open(html.resolve().as_uri())


if __name__ == "__main__":
    main()
