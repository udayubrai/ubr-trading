"""Backtest report for the UBR Momentum Rotation system.

  1. Full history (2018 → today) vs NIFTY: equity curve, drawdown, year by year
  2. Robustness: the same rules with the fortnightly calendar started on each of its 10 possible days,
     and neighbouring settings (10/15/20 stocks × weekly/fortnightly/monthly) — judge by the range, not one number
  3. Paper trade of the last 12 months from a fresh start: balance sheet, month by month, complete ledger

    python backtest.py --capital 1000000 --months 12
"""
import argparse
import itertools
import json
import webbrowser
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import momentum as M

ROOT = Path(__file__).parent
SUMMARY = ROOT / "strategy_summary.json"


def phase_study(P, S, p, capital, s12):
    rows, base = [], M.ANCHOR
    idx = P["close"].index
    a = idx.searchsorted(base)
    for k in range(p.rebalance):
        M.ANCHOR = idx[a + k]
        eq, _ = M.backtest(P, S, p, capital)
        f, _ = M.backtest(P, S, p, capital, start=s12)
        m = M.metrics(eq.Equity)
        rows.append(dict(StartDay=k + 1, CAGR=m["CAGR"], MaxDD=m["MaxDD"], Sharpe=m["Sharpe"],
                         Last12Fresh=(f.Equity.iloc[-1] / capital - 1) * 100))
    M.ANCHOR = base
    return pd.DataFrame(rows)


def neighbours(P, S, capital, s12):
    rows = []
    for n, reb, reg in itertools.product([10, 15, 20], [5, 10, 21], ["off", "nobuy"]):
        p = M.Params(n=n, rebalance=reb, regime=reg)
        eq, T = M.backtest(P, S, p, capital)
        f, _ = M.backtest(P, S, p, capital, start=s12)
        m = M.metrics(eq.Equity)
        rows.append(dict(Stocks=n, EveryDays=reb, Regime=reg, CAGR=m["CAGR"], MaxDD=m["MaxDD"], Sharpe=m["Sharpe"],
                         Last12Fresh=(f.Equity.iloc[-1] / capital - 1) * 100, Trades=len(T)))
    return pd.DataFrame(rows)


def build_html(a, p, eq, T, nifty_eq, ph, nb, peq, PT, s12, end):
    import plotly.graph_objects as go
    from theme import esc, page, table
    m, mn = M.metrics(eq.Equity), M.metrics(nifty_eq)
    figs = {}
    f = go.Figure()
    f.add_scatter(x=eq.index, y=eq.Equity / eq.Equity.iloc[0] * 100, name="Momentum rotation", line=dict(color="#7c3aed", width=2.5))
    f.add_scatter(x=nifty_eq.index, y=nifty_eq / nifty_eq.iloc[0] * 100, name="NIFTY 50", line=dict(color="#94a3b8", width=2))
    f.update_layout(height=420, margin=dict(l=50, r=10, t=10, b=30), template="plotly_white", hovermode="x unified",
                    yaxis_type="log", yaxis_title="Growth of 100 (log scale)", legend=dict(orientation="h", y=1.08))
    figs["eq"] = json.loads(f.to_json())
    dd = (eq.Equity / eq.Equity.cummax() - 1) * 100
    ndd = (nifty_eq / nifty_eq.cummax() - 1) * 100
    g = go.Figure()
    g.add_scatter(x=dd.index, y=dd, fill="tozeroy", name="Portfolio", line=dict(color="#dc2626"))
    g.add_scatter(x=ndd.index, y=ndd, name="NIFTY", line=dict(color="#94a3b8", dash="dot"))
    g.update_layout(height=240, margin=dict(l=50, r=10, t=10, b=30), template="plotly_white", hovermode="x unified",
                    yaxis_title="% below peak", legend=dict(orientation="h", y=1.15))
    figs["dd"] = json.loads(g.to_json())
    n12 = nifty_eq[nifty_eq.index >= s12]
    h = go.Figure()
    h.add_scatter(x=peq.index, y=(peq.Equity / a.capital - 1) * 100, name="Paper portfolio", line=dict(color="#15803d", width=2.5))
    h.add_scatter(x=n12.index, y=(n12 / n12.iloc[0] - 1) * 100, name="NIFTY 50", line=dict(color="#94a3b8"))
    h.add_bar(x=peq.index, y=peq.Holdings, name="Stocks held", yaxis="y2", marker_color="rgba(14,116,144,.25)")
    h.update_layout(height=360, margin=dict(l=50, r=50, t=10, b=30), template="plotly_white", hovermode="x unified",
                    yaxis_title="Return %", yaxis2=dict(overlaying="y", side="right", showgrid=False, title="Stocks"),
                    legend=dict(orientation="h", y=1.1))
    figs["paper"] = json.loads(h.to_json())

    yr = pd.DataFrame({"Portfolio %": M.yearly(eq.Equity), "NIFTY %": M.yearly(nifty_eq)})
    yr["Difference"] = yr["Portfolio %"] - yr["NIFTY %"]
    yr = yr.round(1).reset_index(names="Year")
    yr["Year"] = yr.Year.astype(str)
    yr.loc[len(yr) - 1, "Year"] += " (YTD)"

    def kpi(lab, v, sub, col):
        return f'<div class="kpi" style="--kc:{col}"><span>{lab}</span><b>{v}</b><small>{sub}</small></div>'

    # ---- paper trade balance sheet
    closed, op = PT[PT.Reason != "OPEN"], PT[PT.Reason == "OPEN"]
    real = closed.NetPnL.sum()
    unreal = op.NetPnL.sum()
    cash_end = peq.Cash.iloc[-1]
    bs = pd.DataFrame([
        ("Starting capital", a.capital),
        ("Total bought", PT.BuyValue.sum()),
        ("Total sold (closed positions)", closed.SellValue.sum()),
        ("Gross profit on closed positions", (closed.SellValue - closed.BuyValue).sum()),
        ("Charges on closed positions", -closed.Charges.sum()),
        ("Booked (realised) net P&L", real),
        ("Open positions: cost", op.BuyValue.sum()),
        ("Open positions: value at last close", op.SellValue.sum()),
        ("Open positions: unrealised P&L (after buy charges)", unreal),
        ("Cash at the end", cash_end),
        ("Ending portfolio value (cash + shares)", peq.Equity.iloc[-1]),
        ("TOTAL NET P&L", peq.Equity.iloc[-1] - a.capital),
        ("All charges paid", PT.Charges.sum()),
    ], columns=["Item", "Amount ₹"])
    mon = (peq.Equity.resample("ME").last())
    mon = pd.DataFrame({"End value": mon, "Month P&L": mon.diff().fillna(mon.iloc[0] - a.capital)})
    mon["Month %"] = mon["Month P&L"] / (mon["End value"] - mon["Month P&L"]) * 100
    mon["Cumulative %"] = (mon["End value"] / a.capital - 1) * 100
    mon.index = mon.index.strftime("%b %Y")
    mon = mon.round(1).reset_index(names="Month")

    def ledger(df):
        x = df.copy()
        x["BuyDate"] = x.BuyDate.dt.strftime("%d %b %y")
        x["SellDate"] = x.SellDate.dt.strftime("%d %b %y").fillna("open")
        cols = ["Ticker", "Sector", "BuyDate", "BuyPrice", "Qty", "BuyValue", "SellDate", "SellPrice", "SellValue",
                "Charges", "NetPnL", "ReturnPct", "Days", "Reason"]
        return table(x[cols].round(2), cols, sector_col="Sector", signed=("NetPnL", "ReturnPct"))

    pv, pn = (peq.Equity.iloc[-1] / a.capital - 1) * 100, (n12.iloc[-1] / n12.iloc[0] - 1) * 100
    k1 = "".join([kpi("CAGR since 2018", f"{m['CAGR']:.1f}%", f"NIFTY {mn['CAGR']:.1f}%", "#7c3aed"),
                  kpi("Worst drop", f"{m['MaxDD']:.1f}%", f"NIFTY {mn['MaxDD']:.1f}%", "#dc2626"),
                  kpi("Sharpe", f"{m['Sharpe']:.2f}", f"NIFTY {mn['Sharpe']:.2f}", "#0e7490"),
                  kpi("Range over 10 start days", f"{ph.CAGR.min():.0f}–{ph.CAGR.max():.0f}%", "CAGR", "#d97706"),
                  kpi("Trades", f"{len(T)}", f"≈ {len(T) / ((eq.index[-1] - eq.index[0]).days / 365.25):.0f} per year", "#1d4ed8")])
    k2 = "".join([kpi("Last 12 months", f"{pv:+.1f}%", f"₹{peq.Equity.iloc[-1] - a.capital:+,.0f} on ₹{a.capital:,.0f}", "#15803d" if pv >= 0 else "#b91c1c"),
                  kpi("NIFTY same period", f"{pn:+.1f}%", f"{s12:%d %b %Y} → {end:%d %b %Y}", "#64748b"),
                  kpi("Range over 10 start days", f"{ph.Last12Fresh.min():+.1f}… {ph.Last12Fresh.max():+.1f}%", "last 12 months, fresh start", "#d97706"),
                  kpi("Positions", f"{len(PT)}", f"{len(closed)} sold · {len(op)} held now", "#1d4ed8"),
                  kpi("Charges", f"₹{PT.Charges.sum():,.0f}", f"{PT.Charges.sum() / a.capital * 100:.1f}% of capital", "#d97706")])
    body = f"""<div class="banner">Rules: hold the {p.n} strongest stocks by 6- and 12-month volatility-adjusted momentum, equal money in each;
only stocks above their 200-day average, within 25% of their 52-week high and trading ≥ ₹10 cr a day; max {p.max_sector} per sector.
Every {p.rebalance} trading days: sell a holding that falls out of the top {int(p.buffer * p.n)} or loses its trend, buy the best replacements at the next open.
{'No new buys while NIFTY is below its 200-day average.' if p.regime == 'nobuy' else ''} Full delivery charges.
<b>The stock list is today's (survivorship bias): past winners that later fell out of the index are missing, so real results would be lower —
for momentum this bias is large. Treat the CAGR as an upper bound.</b></div>
<section><h2>🧾 Last 12 months, paper traded from a fresh start</h2><div class="kpis">{k2}</div>
<div class="ichart" style="height:360px" data-fig="paper"></div></section>
<section><h2>Balance sheet</h2>{table(bs, list(bs.columns), signed=("Amount ₹",), nd=0)}</section>
<section><h2>Month by month</h2>{table(mon, list(mon.columns), signed=("Month P&L", "Month %", "Cumulative %"))}</section>
<section><h2>🟢 Holdings at the end</h2>{ledger(op) if len(op) else '<p>None.</p>'}</section>
<section><h2>📒 Every sale in the last 12 months</h2>{ledger(closed.sort_values("SellDate", ascending=False)) if len(closed) else '<p>None.</p>'}</section>
<section><h2>📈 Since 2018 vs NIFTY</h2><div class="kpis">{k1}</div><div class="ichart" data-fig="eq"></div>
<div class="ichart short" data-fig="dd"></div></section>
<section><h2>Year by year</h2>{table(yr, list(yr.columns), signed=("Portfolio %", "NIFTY %", "Difference"), nd=1)}</section>
<section><h2>🧪 Robustness: same rules, each possible rebalance start day</h2>
<p class="muted">Results depend partly on which day the fortnightly cycle starts. This shows all of them: expect anything in this range.</p>
{table(ph.round(2), list(ph.columns), signed=("Last12Fresh",))}</section>
<section><h2>🧪 Neighbouring settings</h2><p class="muted">Chosen: {esc(p.label())}. A sound rule set works across its neighbours too.
10 stocks was too concentrated (lost money in the last year); 15–20 held up.</p>
{table(nb.round(2), list(nb.columns), signed=("Last12Fresh",))}</section>"""
    return page("Momentum rotation · backtest & 12-month paper trade", "Backtest", esc(f"generated {datetime.now():%d %b %Y %H:%M}"), body, figs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--months", type=int, default=12)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    p = M.Params()
    print("[1/4] Prices…")
    P, nifty = M.load()
    S = M.signals(P, nifty)
    end = P["close"].index[-1]
    s12 = P["close"].index[P["close"].index.searchsorted(end - pd.DateOffset(months=a.months))]
    print("[2/4] Full backtest + paper trade…")
    eq, T = M.backtest(P, S, p, a.capital)
    peq, PT = M.backtest(P, S, p, a.capital, start=s12)
    print("[3/4] Robustness checks…")
    ph = phase_study(P, S, p, a.capital, s12)
    nb = neighbours(P, S, a.capital, s12)
    nifty_eq = nifty.Close.reindex(eq.index).ffill()
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    html = out / f"momentum_backtest_{end.date()}.html"
    print("[4/4] Report…")
    html.write_text(build_html(a, p, eq, T, nifty_eq, ph, nb, peq, PT, s12, end), encoding="utf-8")
    PT.to_csv(out / f"momentum_paper_{end.date()}.csv", index=False)
    m, mn = M.metrics(eq.Equity), M.metrics(nifty_eq)
    n12 = nifty_eq[nifty_eq.index >= s12]
    SUMMARY.write_text(json.dumps(dict(
        generated=datetime.now().isoformat(timespec="minutes"), params=asdict(p), since=str(eq.index[0].date()),
        cagr=round(m["CAGR"], 1), maxdd=round(m["MaxDD"], 1), sharpe=round(m["Sharpe"], 2),
        nifty_cagr=round(mn["CAGR"], 1), nifty_maxdd=round(mn["MaxDD"], 1),
        cagr_range=[round(ph.CAGR.min(), 1), round(ph.CAGR.max(), 1)],
        last12=round((peq.Equity.iloc[-1] / a.capital - 1) * 100, 1),
        last12_range=[round(ph.Last12Fresh.min(), 1), round(ph.Last12Fresh.max(), 1)],
        nifty_last12=round((n12.iloc[-1] / n12.iloc[0] - 1) * 100, 1)), indent=2))
    print(f"\nSince {eq.index[0].date()}: CAGR {m['CAGR']:.1f}% (NIFTY {mn['CAGR']:.1f}%) · max DD {m['MaxDD']:.1f}% "
          f"(NIFTY {mn['MaxDD']:.1f}%) · CAGR range over start days {ph.CAGR.min():.1f}–{ph.CAGR.max():.1f}%")
    print(f"Last {a.months} months fresh start: {(peq.Equity.iloc[-1] / a.capital - 1) * 100:+.1f}% "
          f"(range {ph.Last12Fresh.min():+.1f}… {ph.Last12Fresh.max():+.1f}%) · NIFTY {(n12.iloc[-1] / n12.iloc[0] - 1) * 100:+.1f}%")
    print(f"→ {html}")
    if not a.no_open:
        webbrowser.open(html.resolve().as_uri())


if __name__ == "__main__":
    main()
