"""Daily swing report (run after 15:30 IST). Delivery / CNC only, no intraday.

1. Checks your open positions (positions.csv) and says HOLD / SELL / raise stop-loss.
2. Scans all stocks for today's signals from the *validated* swing strategies (swing_params.json).
3. Gives entry limit, stop-loss, target / exit rule, max holding days and quantity for your capital.

    python swing_daily.py --capital 1000000 --risk-pct 1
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
from swing_engine import COOLDOWN, EXIT_TEXT, HOLDS, TRAIL_ATR, events, plan, prepare, setups, simulate
from swing_tune import load
from universe import SECTORS, to_ticker

ROOT = Path(__file__).parent
PARAMS = ROOT / "swing_params.json"
POSITIONS = ROOT / "positions.csv"
POS_COLS = ["Ticker", "Strategy", "EntryDate", "EntryPrice", "Qty", "Stop", "Target", "Exit", "StopATR", "MaxHoldDays"]
SECTOR_OF = {to_ticker(s): sec for sec, names in SECTORS.items() for s in names}


# ------------------------------------------------------------------ open positions
def check_positions(daily, nifty):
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
        d = prepare(daily[t], nifty)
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
def scan(daily, nifty, strategies, a):
    rows, frames = [], {}
    for t, df in daily.items():
        if (df.Close * df.Volume).tail(20).mean() / 1e7 < a.min_turnover:
            continue
        d = prepare(df, nifty)
        S = setups(d)
        hits = []
        for sid, s in strategies.items():
            p = s["params"]
            mask, base, _ = S[p["setup"]]
            fired = bool(mask.iloc[-1]) and not mask.iloc[-COOLDOWN:-1].fillna(False).any()
            if not fired or (p["market_filter"] and not bool(d.MktOK.iloc[-1])):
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
            if p["market_filter"]:
                mine = mine[mine.MktOK]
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
                             StockTrades=sn, StockAvgR=None if not sn else round(sr, 2),
                             RS_vs_Nifty=round(d.RS63.iloc[-1] * 100, 1), RSI=round(d.RSI.iloc[-1], 1), **pl,
                             Exit=p["exit"], StopATR=p["stop_atr"]))
    sig = pd.DataFrame(rows)
    if sig.empty:
        return sig, frames
    sig = sig.sort_values(["Validated", "Score"], ascending=False)
    return sig, frames


def pick(sig, open_pos, a):
    """Best strategy per stock, max 2 per sector, up to free slots."""
    if sig.empty:
        return sig
    v = sig[sig.Validated & (sig.Qty > 0)].drop_duplicates("Ticker")
    held = set(open_pos.Ticker) if len(open_pos) else set()
    v = v[~v.Ticker.isin(held)]
    slots = max(0, a.max_positions - len(held))
    v = v.groupby("Sector", group_keys=False).head(2)
    return v.head(slots)


# -------------------------------------------------------------------------- report
def build_html(ctx):
    a, sp, pos, sig, buys = ctx["args"], ctx["params"], ctx["pos"], ctx["sig"], ctx["buys"]
    reg = ctx["regime"]
    strat = pd.DataFrame([dict(Strategy=k, Validated=v["validated"], Rule=v["rule"],
                               MarketFilter=v["params"]["market_filter"], StopATR=v["params"]["stop_atr"],
                               Exit=v["params"]["exit"], TrainTrades=v["train"]["n"], TrainAvgR=v["train"]["avgR"],
                               TestTrades=v["test"]["n"], AvgNetR=v["test"]["avgR"], TestWin=v["test"]["win"],
                               TestPF=v["test"]["pf"], AvgDays=v["test"]["days"], AvgRetPct=v["test"]["ret"],
                               PositiveYears=v.get("positive_years"),
                               Last2Years=", ".join(f"{f['year']}: {f['avgR']:+.2f}R" for f in v.get("folds", [])[-2:]),
                               Robust=v["robust_share"]) for k, v in sp["strategies"].items()])
    strat = strat.sort_values(["Validated", "AvgNetR"], ascending=False)

    # ---- step-by-step action list
    steps = []
    if len(pos):
        sells = pos[pos.Action.str.startswith("SELL")]
        raises = pos[pos.Action.str.contains("raise")]
        steps.append(f"<li><b>Exits:</b> {len(sells)} position(s) to sell: "
                     + (", ".join(f"{r.Ticker} ({r.Action})" for _, r in sells.iterrows()) or "none") + "</li>")
        steps.append(f"<li><b>Stop-loss updates:</b> "
                     + (", ".join(f"{r.Ticker} → {r.CurrentStop}" for _, r in raises.iterrows()) or "none")
                     + ". Modify your GTT/SL orders.</li>")
    else:
        steps.append("<li><b>Exits:</b> no open positions recorded in positions.csv.</li>")
    if len(buys):
        steps.append("<li><b>New buys for tomorrow:</b> " + ", ".join(
            f"{r.Ticker} ×{r.Qty} (limit {r.BuyLimit}, SL {r.Stop})" for _, r in buys.iterrows())
            + ". Place a limit buy at the open. If the open is above the limit, skip the trade.</li>")
    else:
        steps.append("<li><b>New buys:</b> none today. Cash is a position.</li>")
    steps.append("<li>After each buy fills, place a <b>GTT stop-loss</b> (and a target where one is given), then add the row "
                 "to positions.csv. A ready-made row is in today's swing_orders CSV.</li>")

    figs, cards = {}, []
    for i, (_, r) in enumerate(buys.iterrows()):
        fid = f"g{i}"
        row = {"Entry": r.RefPrice, "StopLoss": r.Stop, "Target1": r.Target if r.Target else r.Ref2R,
               "Target2": round(r.RefPrice + 3 * (r.RefPrice - r.Stop), 2)}
        figs[fid] = json.loads(trade_chart(ctx["frames"][r.Ticker], row).to_json())
        cards.append(f'<details data-fig="{fid}"><summary><b>{r.Ticker}</b> · {r.Strategy} · {r.Horizon}'
                     f' <span class="badge ok">score {r.Score}</span></summary><p>'
                     f'<b>Buy</b> {r.Qty} shares at tomorrow\'s open, limit ≤ {r.BuyLimit} (ref close {r.RefPrice})<br>'
                     f'<b>Stop-loss</b> {r.Stop} ({r.StopPct}% · risk ₹{r.RiskINR:,.0f}) · <b>Target</b> '
                     f'{r.Target or "none (rule-based exit)"}<br><b>Exit rule</b> {r.ExitRule} · '
                     f'<b>Sell anyway after</b> {r.MaxHoldDays} trading days<br>'
                     f'<b>Rule</b> {html_escape(sp["strategies"][r.Strategy]["rule"])}<br>'
                     f'Strategy out-of-sample: {r.StrategyTestR}R per trade, {r.StrategyWin}% win · this stock\'s '
                     f'history: {r.StockTrades} trades, avg {r.StockAvgR}R</p>'
                     f'<div id="{fid}" style="min-height:600px"></div></details>')

    buy_cols = ["Ticker", "Strategy", "Horizon", "Score", "RefPrice", "BuyLimit", "Stop", "StopPct", "Target",
                "MaxHoldDays", "Qty", "Capital", "RiskINR", "StrategyTestR", "StockTrades", "StockAvgR"]
    sig_cols = ["Ticker", "Sector", "Strategy", "Validated", "Score", "RefPrice", "BuyLimit", "Stop", "Target",
                "MaxHoldDays", "Qty", "StrategyTestR", "StockAvgR", "RS_vs_Nifty", "RSI"]
    pos_cols = ["Ticker", "Strategy", "EntryDate", "EntryPrice", "Qty", "Close", "PnLPct", "PnL", "R_now",
                "DaysHeld", "MaxHoldDays", "CurrentStop", "Target", "Action"]
    nval = int(strat.Validated.sum())
    vs = [v for v in sp["strategies"].values() if v["validated"] and v.get("folds")]
    cy = max((f["year"] for v in vs for f in v["folds"]), default=None)
    neg = [v for v in vs if v["folds"][-1]["year"] == cy and v["folds"][-1]["avgR"] < 0]
    health = (f'<p class="note"><b>Strategy health warning:</b> {len(neg)} of {len(vs)} validated strategies are losing '
              f'money in {cy} so far. These setups earn most in trending years and give some back in choppy ones '
              f'(as in 2022). Until this recovers, <b>halve your risk per trade</b> (use --risk-pct {a.risk_pct / 2:g}) '
              f'and prefer the strategies with the best Last2Years.</p>') if vs and len(neg) > len(vs) / 2 else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Daily Swing Report · {ctx['asof']}</title><script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>{CSS} ol li{{margin:6px 0}}</style></head><body>
<header><h1>Daily swing report: delivery trades held days to months</h1><div class="muted">Data up to the close of
{ctx['asof']} · generated {datetime.now(IST):%d %b %Y %H:%M} IST · capital ₹{a.capital:,.0f}, risk {a.risk_pct}% per trade,
max {a.max_positions} positions · educational tool, not investment advice</div></header><main>
<div class="kpis">
<div class="kpi">NIFTY regime<b>{reg}</b></div>
<div class="kpi">Validated strategies<b>{nval} / {len(strat)}</b><span class="muted">profitable after costs in unseen years</span></div>
<div class="kpi">Signals today<b>{len(sig)}</b><span class="muted">{int(sig.Validated.sum()) if len(sig) else 0} from validated strategies</span></div>
<div class="kpi">Open positions<b>{len(pos)}</b></div></div>{health}
<section><h2>Today's action list</h2><ol>{''.join(steps)}</ol></section>
<nav><a href="#buys">New buys</a><a href="#pos">Open positions</a><a href="#signals">All signals</a><a href="#strat">Strategies</a></nav>
<section id="buys"><h2>New buys for tomorrow</h2><p class="muted">Best validated strategy per stock, at most 2 per sector,
up to your free position slots. Quantity is sized so that hitting the stop loses {a.risk_pct}% of capital, with at most 20% of capital in one stock.</p>
{_table(buys[buy_cols]) if len(buys) else '<p>No validated signals today.</p>'}{''.join(cards)}</section>
<section id="pos"><h2>Open positions (from positions.csv)</h2>{_table(pos[pos_cols]) if len(pos) else
'<p class="muted">positions.csv is empty. Add a row each time a buy fills.</p>'}</section>
<section id="signals"><h2>All signals today</h2><p class="muted">Faded rows come from strategies that are not validated: watch only, don't trade them.</p>
{_table(sig[sig_cols], fade=lambda r: not r.Validated) if len(sig) else '<p>None.</p>'}</section>
<section id="strat"><h2>Strategies: 10-year expanding walk-forward</h2><p class="muted">Each year from {sp['test'][0]} to
{sp['test'][1]} was traded using settings chosen <b>only from the years before it</b>, and those out-of-sample years are combined below.
AvgNetR is the average result per trade in R (1R = amount risked) after STT, stamp duty, exchange, SEBI, GST, DP charges and slippage.
Validated means ≥ {sp['rules']['min_test_avgR']}R per trade, PF ≥ {sp['rules']['min_test_pf']}, ≥ {sp['rules']['min_test']} trades,
and profitable in ≥ {sp['rules'].get('min_positive_years', 0.6):.0%} of test years. Results are per trade (overlapping trades are not
capped by capital) on today's stock list, so survivorship bias makes them optimistic.</p>{_table(strat, fade=lambda r: not r.Validated)}</section>
</main><footer>Data: Yahoo Finance daily (adjusted). Past results don't guarantee future returns. Not investment advice.</footer>
<script>const FIGS={json.dumps(figs)};
document.querySelectorAll('details[data-fig]').forEach(d=>d.addEventListener('toggle',()=>{{const id=d.dataset.fig,el=document.getElementById(id);
if(d.open&&!el.dataset.done){{const f=FIGS[id];if(matchMedia('(prefers-color-scheme: dark)').matches){{f.layout.template=undefined;
Object.assign(f.layout,{{paper_bgcolor:'#1e1e1c',plot_bgcolor:'#1e1e1c',font:{{color:'#ececea'}}}});}}
Plotly.newPlot(el,f.data,f.layout,{{responsive:true,displaylogo:false}});el.dataset.done=1;}}}}));</script></body></html>"""


def html_escape(s):
    import html
    return html.escape(str(s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--risk-pct", type=float, default=1.0)
    ap.add_argument("--max-positions", type=int, default=10)
    ap.add_argument("--min-turnover", type=float, default=10.0, help="20-day avg traded value, ₹ crore")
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

    print("[2/4] Checking open positions…")
    pos = check_positions(daily, nifty)
    print("[3/4] Scanning today's signals…")
    sig, frames = scan(daily, nifty, sp["strategies"], a)
    buys = pick(sig, pos, a)
    nd = prepare(nifty, nifty)
    x = nd.iloc[-1]
    regime = ("Uptrend" if x.Close > x.EMA50 > x.EMA200 else
              "Downtrend" if x.Close < x.EMA50 < x.EMA200 else "Sideways")

    print("[4/4] Writing report…")
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    base = out / f"swing_daily_{asof}"
    ctx = dict(args=a, params=sp, pos=pos, sig=sig, buys=buys, frames=frames, regime=regime, asof=asof)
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
