"""Portfolio-level backtest of the daily swing system: one account, real constraints, out-of-sample.

How it trades (2019 → today), exactly as the daily report would have:
  * each year Y uses, per strategy, the settings the walk-forward picked from years before Y only
    (stored in swing_params.json → folds), and trades a strategy in year Y only if those settings
    earned ≥ ADMIT_R per trade on the earlier years (information you would have had at the time)
  * signal at the close → buy at next open; same stops / targets / exit rules / holding limits as the tuner
  * max positions, max 2 per sector, one position per stock, risk % of current equity per trade,
    position ≤ 20% of equity, no margin; when slots are short, higher-ranked strategies go first
  * full Indian delivery costs on every round trip

Outputs: equity curve vs NIFTY, drawdown, CAGR, Sharpe, Sortino, Calmar, yearly returns, per-strategy P&L.
Survivorship bias: the stock list is today's, so results are optimistic.

    python portfolio.py --capital 1000000 --risk-pct 0.5 --max-positions 20

Rule variants tested (Dec 2026, 2019-2026): 10 positions × 1% risk 9.8% CAGR / −34.5% max DD; months-only 12.8% / −32.8%;
admit ≥ 0.20R 11.1% / −24.7%; 20 positions × 0.5% risk 13.0% / −28.5% (Sharpe 0.48); NIFTY 11.7% / −38.4% (Sharpe 0.36).
Higher-risk check (Dec 2026): results swing ±4% CAGR on tie-breaks alone, so settings were judged on neighbourhoods
(reports/portfolio_risk_grid.csv, portfolio_risk_neighbourhood.csv). Requiring 2-3 strategies to agree did NOT improve
trades. Strong-history strategies (≥ 0.25R on earlier years) at 0.75-1.25% risk averaged ~13-14% CAGR with ~−20…−23%
max drawdown; 1.5%+ risk or 8-10 positions was worse. Default: --risk-pct 1.25 --max-positions 20 --admit 0.25.
"""
import argparse
import json
import webbrowser
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from swing_engine import FILTERS, delivery_costs, events, prepare, simulate
from swing_tune import context, load
from universe import SECTORS, to_ticker

ROOT = Path(__file__).parent
PARAMS = ROOT / "swing_params.json"
SUMMARY = ROOT / "portfolio_summary.json"
SECTOR_OF = {to_ticker(s): sec for sec, names in SECTORS.items() for s in names}
ADMIT_R = 0.10        # minimum in-sample avg R (earlier years only) to trade a strategy in the next year
RF = 0.065            # risk-free rate for Sharpe / Sortino (Indian T-bill, approx.)
MAX_PER_SECTOR = 2


def year_plan(sp: dict, admit: float = ADMIT_R, horizons=None) -> pd.DataFrame:
    rows = []
    for sid, s in sp["strategies"].items():
        p = s["params"]
        for f in s.get("folds", []):
            mkt, k, ex = f["combo"]
            if f.get("trainR", -1) >= admit and (not horizons or p["hold"] in horizons):
                rows.append(dict(Setup=p["setup"], Hold=p["hold"], Year=f["year"], Mkt=mkt, StopATR=float(k),
                                 Exit=ex, TrainR=f["trainR"], Strategy=sid))
    return pd.DataFrame(rows)


def candidates(daily, nifty, ctx, plan: pd.DataFrame) -> pd.DataFrame:
    keep = []
    for n, (t, df) in enumerate(daily.items(), 1):
        d = prepare(df, nifty, ctx)
        ev = events(t, d)
        if not len(ev):
            continue
        ev = ev[ev.Date.dt.year.isin(plan.Year.unique())]
        ev = ev[ev.Setup.isin(plan.Setup.unique())]
        if not len(ev):
            continue
        res = simulate(ev, d)
        if not len(res):
            continue
        res["Year"] = pd.DatetimeIndex(res.Date).year
        m = res.merge(plan, on=["Setup", "Hold", "Year", "StopATR", "Exit"])
        if len(m):
            ok = np.zeros(len(m), bool)
            for f in FILTERS:
                ok |= (m.Mkt.values == f) & m[f"F_{f}"].values.astype(bool)
            keep.append(m[ok].drop(columns=[c for c in m if c.startswith("F_")]))
        if n % 30 == 0:
            print(f"  {n}/{len(daily)} stocks")
    c = pd.concat(keep, ignore_index=True)
    c["Sector"] = c.Ticker.map(SECTOR_OF).fillna("")
    return c.sort_values(["EntryDate", "TrainR"], ascending=[True, False]).reset_index(drop=True)


def run(cands: pd.DataFrame, closes: pd.DataFrame, capital: float, risk_pct: float, max_pos: int):
    days = closes.index[closes.index >= cands.EntryDate.min()]
    by_entry = {k: g for k, g in cands.groupby("EntryDate")}
    cash, open_, trades, curve = capital, [], [], []
    equity = capital
    for day in days:
        # ---- entries at the open (sized on yesterday's equity)
        for _, c in by_entry.get(day, pd.DataFrame()).iterrows():
            if len(open_) >= max_pos or any(p["Ticker"] == c.Ticker for p in open_):
                continue
            if sum(p["Sector"] == c.Sector for p in open_) >= MAX_PER_SECTOR:
                continue
            qty = np.floor(min(equity * risk_pct / 100 / c.RiskPS, 0.2 * equity / c.Entry, cash / c.Entry))
            if qty < 1:
                continue
            cash -= qty * c.Entry
            open_.append(dict(c, qty=qty))
        # ---- exits (stop / target / rule / time) on their exit day
        still = []
        for p in open_:
            if p["ExitDate"] <= day:
                cost = float(delivery_costs(p["Entry"], p["ExitPx"], p["qty"]))
                cash += p["qty"] * p["ExitPx"] - cost
                pnl = p["qty"] * (p["ExitPx"] - p["Entry"]) - cost
                trades.append(dict(Ticker=p["Ticker"], Sector=p["Sector"], Strategy=p["Strategy"],
                                   EntryDate=p["EntryDate"], ExitDate=p["ExitDate"], Entry=p["Entry"],
                                   ExitPx=p["ExitPx"], Qty=p["qty"], PnL=pnl, R=pnl / (p["RiskPS"] * p["qty"]),
                                   Why=p["Why"], Days=p["Days"]))
            else:
                still.append(p)
        open_ = still
        mv = sum(p["qty"] * closes.at[day, p["Ticker"]] for p in open_)
        equity = cash + mv
        curve.append(dict(Date=day, Equity=equity, Invested=mv / equity, Positions=len(open_)))
    return pd.DataFrame(curve).set_index("Date"), pd.DataFrame(trades)


def metrics(eq: pd.Series) -> dict:
    r = eq.pct_change().dropna()
    yrs = (eq.index[-1] - eq.index[0]).days / 365.25
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1
    dd = eq / eq.cummax() - 1
    ex = r - RF / 252
    down = r[r < 0].std() * np.sqrt(252)
    return dict(CAGR=cagr * 100, Vol=r.std() * np.sqrt(252) * 100,
                Sharpe=ex.mean() / r.std() * np.sqrt(252) if r.std() > 0 else np.nan,
                Sortino=(r.mean() * 252 - RF) / down if down > 0 else np.nan,
                MaxDD=dd.min() * 100, Calmar=cagr / -dd.min() if dd.min() < 0 else np.nan,
                Final=eq.iloc[-1], Years=yrs)


def build_html(curve, trades, nifty_eq, m, mn, a) -> str:
    import plotly.graph_objects as go
    from theme import esc, page, table
    eq = curve.Equity
    fig = go.Figure()
    fig.add_scatter(x=eq.index, y=eq / eq.iloc[0] * 100, name="Swing portfolio", line=dict(color="#7c3aed", width=2.5))
    fig.add_scatter(x=nifty_eq.index, y=nifty_eq / nifty_eq.iloc[0] * 100, name="NIFTY 50 (price)",
                    line=dict(color="#94a3b8", width=2))
    fig.update_layout(height=420, margin=dict(l=40, r=10, t=10, b=30), legend=dict(orientation="h", y=1.08),
                      yaxis_title="Growth of 100", hovermode="x unified", template="plotly_white")
    dd = (eq / eq.cummax() - 1) * 100
    ndd = (nifty_eq / nifty_eq.cummax() - 1) * 100
    fig2 = go.Figure()
    fig2.add_scatter(x=dd.index, y=dd, name="Portfolio drawdown", fill="tozeroy", line=dict(color="#dc2626"))
    fig2.add_scatter(x=ndd.index, y=ndd, name="NIFTY drawdown", line=dict(color="#94a3b8", dash="dot"))
    fig2.update_layout(height=260, margin=dict(l=40, r=10, t=10, b=30), legend=dict(orientation="h", y=1.15),
                       yaxis_title="% below peak", hovermode="x unified", template="plotly_white")
    figs = {"eq": json.loads(fig.to_json()), "dd": json.loads(fig2.to_json())}

    yr = pd.DataFrame({"Portfolio %": eq.resample("YE").last().pct_change() * 100,
                       "NIFTY %": nifty_eq.resample("YE").last().pct_change() * 100})
    yr.iloc[0] = [(eq.resample("YE").last().iloc[0] / eq.iloc[0] - 1) * 100,
                  (nifty_eq.resample("YE").last().iloc[0] / nifty_eq.iloc[0] - 1) * 100]
    yr["Trades"] = trades.groupby(trades.ExitDate.dt.year).size().reindex(yr.index.year).values
    yr["Win %"] = (trades.assign(w=trades.R > 0).groupby(trades.ExitDate.dt.year).w.mean() * 100
                   ).reindex(yr.index.year).values
    yr.index = yr.index.year.astype(str)
    yr = yr.reset_index(names="Year").round(1)
    yr.loc[len(yr) - 1, "Year"] = f"{yr.Year.iloc[-1]} (YTD)"
    st = trades.groupby("Strategy").agg(Trades=("R", "size"), AvgR=("R", "mean"), WinPct=("R", lambda r: (r > 0).mean() * 100),
                                        PnL=("PnL", "sum"), AvgDays=("Days", "mean")).round(2)
    st = st.sort_values("PnL", ascending=False).reset_index()
    st["PnL"] = st.PnL.round(0)

    vf = ROOT / "reports" / "portfolio_variants.csv"
    variants = ""
    if vf.exists():
        v = pd.read_csv(vf)
        variants = (f'<section><h2>🧪 Portfolio rules compared <small>same signals, different account rules · '
                    f'pick by robustness, not the single best number</small></h2>'
                    f'{table(v, list(v.columns), signed=("AvgR",))}</section>')

    def kpi(label, v, sub, col, unit="%"):
        nd = 2 if unit == "" and isinstance(v, float) else 0 if unit == "" else 1
        return (f'<div class="kpi" style="--kc:{col}"><span>{label}</span><b>{v:,.{nd}f}{unit}</b>'
                f'<small>{sub}</small></div>')
    k = (kpi("CAGR", m["CAGR"], f"NIFTY {mn['CAGR']:.1f}%", "#7c3aed")
         + kpi("Max drawdown", m["MaxDD"], f"NIFTY {mn['MaxDD']:.1f}%", "#dc2626")
         + kpi("Sharpe", m["Sharpe"], f"NIFTY {mn['Sharpe']:.2f} · rf {RF * 100:.1f}%", "#0e7490", "")
         + kpi("Sortino", m["Sortino"], f"NIFTY {mn['Sortino']:.2f}", "#15803d", "")
         + kpi("Calmar", m["Calmar"], f"NIFTY {mn['Calmar']:.2f}", "#d97706", "")
         + kpi("Trades", len(trades), f"win {(trades.R > 0).mean() * 100:.0f}% · avg {trades.R.mean():+.2f}R", "#1d4ed8", ""))
    body = f"""<div class="kpis">{k}</div>
<div class="banner">Out-of-sample simulation {eq.index[0]:%b %Y} → {eq.index[-1]:%b %Y}: every year traded with settings chosen
only from earlier years. ₹{a.capital:,.0f} start · risk {a.risk_pct}% of equity per trade · max {a.max_positions} positions ·
max {MAX_PER_SECTOR} per sector · full delivery costs. Average {curve.Invested.mean() * 100:.0f}% of capital invested.
<b>The stock list is today's (survivorship bias), so real results would be lower.</b> NIFTY is the price index without dividends (~1.2%/yr).</div>
<section><h2>📈 Equity curve vs NIFTY</h2><div class="ichart" data-fig="eq"></div></section>
<section><h2>📉 Drawdown</h2><div class="ichart short" data-fig="dd"></div></section>
{variants}
<section><h2>Year by year</h2>{table(yr, list(yr.columns), signed=("Portfolio %", "NIFTY %"), nd=1)}</section>
<section><h2>Profit by strategy</h2>{table(st, list(st.columns), signed=("AvgR", "PnL"))}</section>
<section><h2>Last 30 closed trades</h2>{table(trades.tail(30).iloc[::-1].assign(
        EntryDate=lambda x: x.EntryDate.dt.date, ExitDate=lambda x: x.ExitDate.dt.date).round(2),
        ["Ticker", "Strategy", "EntryDate", "ExitDate", "Entry", "ExitPx", "Qty", "PnL", "R", "Why"], signed=("PnL", "R"))}</section>"""
    sub = f"Walk-forward portfolio simulation · generated {datetime.now():%d %b %Y %H:%M}"
    return page("Swing portfolio backtest", "Portfolio backtest", esc(sub), body, figs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--risk-pct", type=float, default=1.25)
    ap.add_argument("--max-positions", type=int, default=20)
    ap.add_argument("--admit", type=float, default=0.25, help="min earlier-years avg R to trade a strategy")
    ap.add_argument("--horizons", default="10,30,60", help="holding horizons to trade, e.g. 60 = months only")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    sp = json.loads(PARAMS.read_text())
    plan = year_plan(sp, a.admit, [int(x) for x in a.horizons.split(",")])
    if plan.empty:
        raise SystemExit("No walk-forward folds in swing_params.json. Run: python swing_tune.py")
    print("[1/3] Prices and market context…")
    daily, nifty = load()
    ctx = context(daily, nifty)
    print(f"[2/3] Simulating candidate trades ({plan.Strategy.nunique()} strategies, {plan.Year.nunique()} years)…")
    import hashlib, pickle
    key = ROOT / "cache" / f"portfolio_cands_{hashlib.md5((PARAMS.read_text() + plan.to_csv()).encode()).hexdigest()[:10]}.pkl"
    if key.exists():
        cands = pickle.loads(key.read_bytes())
    else:
        cands = candidates(daily, nifty, ctx, plan)
        key.write_bytes(pickle.dumps(cands))
    closes = pd.DataFrame({t: df.Close for t, df in daily.items()}).reindex(nifty.index).ffill()
    print(f"[3/3] Running the account ({len(cands):,} candidate trades)…")
    curve, trades = run(cands, closes, a.capital, a.risk_pct, a.max_positions)
    nifty_eq = nifty.Close.reindex(curve.index).ffill()
    m, mn = metrics(curve.Equity), metrics(nifty_eq)
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    html = out / "portfolio_backtest.html"
    html.write_text(build_html(curve, trades, nifty_eq, m, mn, a), encoding="utf-8")
    trades.to_csv(out / "portfolio_trades.csv", index=False)
    SUMMARY.write_text(json.dumps(dict(generated=datetime.now().isoformat(timespec="minutes"),
                                       start=str(curve.index[0].date()), end=str(curve.index[-1].date()),
                                       capital=a.capital, risk_pct=a.risk_pct, max_positions=a.max_positions,
                                       portfolio={k: round(v, 3) for k, v in m.items()},
                                       nifty={k: round(v, 3) for k, v in mn.items()},
                                       trades=len(trades), win_pct=round((trades.R > 0).mean() * 100, 1),
                                       avg_r=round(trades.R.mean(), 3)), indent=2))
    print(f"\n{'':10}{'Portfolio':>12}{'NIFTY':>10}")
    for k in ("CAGR", "Vol", "Sharpe", "Sortino", "MaxDD", "Calmar"):
        print(f"{k:10}{m[k]:>12.2f}{mn[k]:>10.2f}")
    print(f"Trades {len(trades)} · win {(trades.R > 0).mean() * 100:.0f}% · avg {trades.R.mean():+.2f}R · "
          f"invested {curve.Invested.mean() * 100:.0f}% · final ₹{m['Final']:,.0f}\n→ {html}")
    if not a.no_open:
        webbrowser.open(html.resolve().as_uri())


if __name__ == "__main__":
    main()
