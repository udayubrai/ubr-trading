"""Day-trading report: backtested intraday setups, today's signals and the next-session watchlist.

    python day_report.py            # full report, opens HTML
    python day_report.py --risk 500 --capital 200000 --no-open
"""
import argparse
import html
import json
import webbrowser
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from data import get_prices
from indicators import adx, atr, ema, supertrend
from intraday import IST, get_intraday, market_open_now, scan_stock, setup_stats
from universe import BENCHMARK, SECTORS, to_ticker

TUNED = Path(__file__).parent / "tuned_params.json"


def next_session_watchlist(daily: dict, edge: pd.DataFrame, min_turnover_cr: float, min_atr_pct: float):
    rows = []
    for t, df in daily.items():
        if len(df) < 60:
            continue
        x = df.iloc[-1]
        a = atr(df, 14).iloc[-1]
        turnover = (df.Close * df.Volume).tail(20).mean() / 1e7
        atr_pct = a / x.Close * 100
        if turnover < min_turnover_cr or atr_pct < min_atr_pct:
            continue
        e20, e50 = ema(df.Close, 20).iloc[-1], ema(df.Close, 50).iloc[-1]
        st = supertrend(df).iloc[-1]
        adx_v = adx(df)[0].iloc[-1]
        H, L, C = x.High, x.Low, x.Close
        P, BC = (H + L + C) / 3, (H + L) / 2
        TC = 2 * P - BC
        BC, TC = min(BC, TC), max(BC, TC)
        cpr_w = (TC - BC) / P * 100
        rng = H - L
        rngs = (df.High - df.Low).tail(7)
        nr7 = rng <= rngs.min()
        inside = H <= df.High.iloc[-2] and L >= df.Low.iloc[-2]
        rvol_d = x.Volume / df.Volume.tail(21).iloc[:-1].mean()
        bias = ("Long" if C > e20 > e50 and st == 1 else
                "Short" if C < e20 < e50 and st == -1 else "Neutral")
        score = (2 if cpr_w < 0.3 else 1 if cpr_w < 0.5 else 0) + (1.5 if nr7 else 0) + (1 if inside else 0) \
            + min(atr_pct, 4) / 2 + (1 if adx_v > 25 else 0) + (1 if bias != "Neutral" else 0) \
            + (0.5 if rvol_d > 1.5 else 0)
        er = edge.loc[t] if t in edge.index else None
        if er is not None and er.Trades >= 8:
            score += float(np.clip(er.AvgNetR * 5, -1.5, 1.5))
        q = 0.3 * a  # intraday stop distance from trigger
        rows.append(dict(
            Ticker=t, Close=round(C, 2), Bias=bias, Score=round(score, 2), ATR_pct=round(atr_pct, 2),
            Turnover_Cr=round(turnover, 0), CPR_width_pct=round(cpr_w, 3), NR7=nr7, InsideDay=inside,
            ADX=round(adx_v, 1), PDH=round(H, 2), PDL=round(L, 2), Pivot=round(P, 2), TC=round(TC, 2),
            BC=round(BC, 2), R1=round(2 * P - L, 2), S1=round(2 * P - H, 2),
            CamR3=round(C + rng * 1.1 / 4, 2), CamS3=round(C - rng * 1.1 / 4, 2),
            LongTrigger=round(H, 2), LongStop=round(H - q, 2), LongT1=round(H + 1.5 * q, 2), LongT2=round(H + 2.5 * q, 2),
            ShortTrigger=round(L, 2), ShortStop=round(L + q, 2), ShortT1=round(L - 1.5 * q, 2), ShortT2=round(L - 2.5 * q, 2),
            BacktestTrades=0 if er is None else int(er.Trades),
            BacktestAvgNetR=None if er is None else round(er.AvgNetR, 3),
        ))
    return pd.DataFrame(rows).sort_values("Score", ascending=False)


def session_chart(feat: pd.DataFrame, sigs: pd.DataFrame, sessions: int = 2):
    days = sorted(feat.date.unique())[-sessions:]
    d = feat[feat.date.isin(days)]
    x = d.index.strftime("%d %b %H:%M")
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.75, 0.25], vertical_spacing=0.03)
    fig.add_candlestick(x=x, open=d.Open, high=d.High, low=d.Low, close=d.Close, name="5m", row=1, col=1)
    for c, col, dash in [("VWAP", "#f59e0b", None), ("ORH", "#64748b", "dot"), ("ORL", "#64748b", "dot"),
                         ("PDH", "#16a34a", "dash"), ("PDL", "#dc2626", "dash"), ("TC", "#a855f7", "dot"),
                         ("BC", "#a855f7", "dot")]:
        fig.add_scatter(x=x, y=d[c], name=c, line=dict(color=col, width=1.2, dash=dash), row=1, col=1)
    for _, s in sigs.iterrows():
        ts = pd.Timestamp(f"{s.Date} {s.SignalTime}").tz_localize(IST)
        if ts in d.index:
            xs = ts.strftime("%d %b %H:%M")
            fig.add_scatter(x=[xs], y=[s.Entry], mode="markers+text", text=[s.Setup], textposition="top center",
                            marker=dict(symbol="triangle-up" if s.Side == "Long" else "triangle-down", size=12,
                                        color="#16a34a" if s.Side == "Long" else "#dc2626"),
                            showlegend=False, row=1, col=1)
    fig.add_bar(x=x, y=d.Volume, marker_color="#94a3b8", name="Volume", row=2, col=1)
    fig.update_layout(height=520, xaxis_rangeslider_visible=False, margin=dict(t=10, b=10, l=10, r=10),
                      legend=dict(orientation="h", y=1.05), template="plotly_white")
    fig.update_xaxes(type="category", nticks=12)
    return json.loads(fig.to_json())


def _table(df, cols=None, fade=None):
    cols = cols or list(df.columns)
    th = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols)
    body = []
    for _, r in df.iterrows():
        tds = []
        for c in cols:
            v = r[c]
            s = "–" if v is None or (isinstance(v, float) and np.isnan(v)) else \
                (f"{v:,.2f}" if isinstance(v, float) else html.escape(str(v)))
            cls = ""
            if c in ("AvgNetR", "NetR", "BacktestAvgNetR") and isinstance(v, (int, float)) and not np.isnan(v):
                cls = ' class="pos"' if v > 0 else ' class="neg"'
            tds.append(f"<td{cls}>{s}</td>")
        rc = ' class="flag"' if fade is not None and fade(r) else ""
        body.append(f"<tr{rc}>{''.join(tds)}</tr>")
    return f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


CSS = """:root{--bg:#f7f7f5;--card:#fff;--fg:#1c1c1a;--mut:#6b6b66;--bd:#e4e4df;--acc:#2563eb;--ok:#15803d;--warn:#b45309;--bad:#b91c1c}
@media (prefers-color-scheme:dark){:root{--bg:#151513;--card:#1e1e1c;--fg:#ececea;--mut:#9a9a94;--bd:#33332f;--acc:#60a5fa;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171}}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:20px 28px;border-bottom:1px solid var(--bd);background:var(--card)}h1{margin:0 0 4px;font-size:22px}
.muted{color:var(--mut)}main{max-width:1400px;margin:0 auto;padding:20px 28px}section{margin:28px 0}h2{font-size:18px;margin:0 0 6px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:16px 0}
.kpi{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:12px 14px}.kpi b{font-size:20px;display:block}
nav{position:sticky;top:0;background:var(--bg);padding:10px 0;display:flex;flex-wrap:wrap;gap:6px;z-index:5;border-bottom:1px solid var(--bd)}
nav a{padding:5px 10px;border:1px solid var(--bd);border-radius:999px;text-decoration:none;color:var(--fg);background:var(--card);font-size:13px}
.tw{overflow-x:auto;background:var(--card);border:1px solid var(--bd);border-radius:10px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:6px 9px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--bd)}
th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){text-align:left}th{font-weight:600;color:var(--mut);font-size:12px}
tr.flag td{opacity:.5}td.pos{color:var(--ok);font-weight:600}td.neg{color:var(--bad)}
details{background:var(--card);border:1px solid var(--bd);border-radius:10px;margin:8px 0;padding:10px 14px}summary{cursor:pointer}
.badge{display:inline-block;font-size:12px;padding:1px 8px;border-radius:999px;border:1px solid var(--bd);margin-left:4px;color:var(--mut)}
.badge.ok{color:var(--ok);border-color:var(--ok)}.badge.warn{color:var(--warn);border-color:var(--warn)}
.note{background:var(--card);border-left:3px solid var(--warn);padding:10px 14px;border-radius:6px}
footer{padding:30px 28px;color:var(--mut);font-size:12px}"""


def build_html(ctx) -> str:
    st, sig, wl, nifty, a = ctx["stats"], ctx["signals"], ctx["watch"], ctx["nifty"], ctx["args"]
    tt, tj = ctx["tuned_tbl"], ctx["tuned"]
    validated = int(tt.Validated.sum()) if len(tt) else 0
    n_setups = len(tt) if len(tt) else len(st)
    if len(tt):
        tuned_html = (f'<section id="tuned"><h2>Tuned setups: walk-forward test</h2><p class="muted">'
                      f'Tuned on {tj["train"][0]} → {tj["train"][1]}, then tested on the unseen sessions {tj["test"][0]} → '
                      f'{tj["test"][1]} (tuning run {tj["generated"][:16]}). <b>Validated</b> means TEST avg net R ≥ '
                      f'{tj["rules"]["min_test_avgR"]} over ≥ {tj["rules"]["min_test"]} trades. Robust is the share of '
                      f'parameter combinations that were profitable in TRAIN; low values mean the winner may be luck. '
                      f'Re-run tune.py weekly.</p>{_table(tt, fade=lambda r: not r.Validated)}</section>')
    else:
        tuned_html = ('<section id="tuned"><h2>Tuned setups</h2><p class="note">No tuned_params.json yet. '
                      'Run <code>python tune.py</code> first.</p></section>')
    figs, cards = {}, []
    for i, (_, r) in enumerate(ctx["chart_rows"].iterrows()):
        fid = f"c{i}"
        figs[fid] = session_chart(ctx["feats"][r.Ticker], sig[sig.Ticker == r.Ticker])
        plan = (f"<b>Long</b> above {r.LongTrigger} · stop {r.LongStop} · T1 {r.LongT1} · T2 {r.LongT2}<br>"
                f"<b>Short</b> below {r.ShortTrigger} · stop {r.ShortStop} · T1 {r.ShortT1} · T2 {r.ShortT2}<br>"
                f"CPR {r.BC}–{r.TC} (width {r.CPR_width_pct}%) · Pivot {r.Pivot} · R1 {r.R1} · S1 {r.S1} · "
                f"Camarilla R3 {r.CamR3} / S3 {r.CamS3}")
        tags = "".join(f'<span class="badge">{t}</span>' for t, on in
                       [("NR7", r.NR7), ("Inside day", r.InsideDay), ("Narrow CPR", r.CPR_width_pct < 0.3)] if on)
        cards.append(f'<details data-fig="{fid}"><summary><b>{r.Ticker}</b> <span class="badge">{r.Bias} bias</span>'
                     f' <span class="badge">score {r.Score}</span>{tags}</summary><p>{plan}</p>'
                     f'<div id="{fid}" style="min-height:520px"></div></details>')

    sig_cols = ["Ticker", "Setup", "SignalTime", "Entry", "Stop", "Target", "RR", "Live", "ExitWhy", "Exit", "NetR",
                "Validated"]
    wl_cols = ["Ticker", "Bias", "Score", "Close", "ATR_pct", "CPR_width_pct", "NR7", "InsideDay", "ADX",
               "LongTrigger", "LongStop", "LongT1", "ShortTrigger", "ShortStop", "ShortT1",
               "BacktestTrades", "BacktestAvgNetR"]
    live_note = ("Signals use each setup's tuned rules. " if len(tt) else "") + (
                 "Market is <b>open</b>: rows with ExitWhy = open are live. Entry shown is the signal-bar close; "
                 "confirm with your broker's live price." if ctx["live"] else
                 "Market is <b>closed</b>: this is a review of the last session's signals and how they played out.")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Day-Trading Report · {ctx['last_session']}</title><script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>{CSS}</style></head><body>
<header><h1>NSE day-trading report</h1><div class="muted">Generated {datetime.now(IST):%d %b %Y %H:%M} IST ·
last intraday session {ctx['last_session']} · {ctx['n_stocks']} liquid stocks · {ctx['n_days']} sessions backtested ·
risk ₹{a.risk:,.0f}/trade, capital ₹{a.capital:,.0f} (MIS 5×) · educational tool, not investment advice</div></header>
<main>
<div class="kpis">
<div class="kpi">NIFTY 50<b>{nifty['close']:,.2f}</b><span class="muted">bias {nifty['bias']} · PDH {nifty['pdh']:,.0f} / PDL {nifty['pdl']:,.0f}</span></div>
<div class="kpi">Validated setups (out-of-sample)<b>{validated} / {n_setups}</b><span class="muted">profitable after costs on unseen sessions</span></div>
<div class="kpi">Backtested trades<b>{int(st.Trades.sum()) if len(st) else 0:,}</b><span class="muted">net of brokerage, STT, GST, stamp, slippage</span></div>
<div class="kpi">Signals last session<b>{len(sig)}</b><span class="muted">{int(sig.Validated.sum()) if len(sig) else 0} from validated setups</span></div>
</div>
<p class="note">Open-source research (see DAY_TRADING_RESEARCH.md) found that most intraday setups have little edge once costs are included.
Only trade setups marked <b>Validated</b>, keep risk per trade small, and square off by 15:15.</p>
<nav><a href="#tuned">Tuned setups</a><a href="#edge">Default rules</a><a href="#signals">Last-session signals</a><a href="#watch">Next-session watchlist</a><a href="#charts">Charts &amp; levels</a><a href="#rules">Rules</a></nav>
{tuned_html}
<section id="edge"><h2>Default rules (as written in the GitHub projects): backtest of the last {ctx['n_days']} sessions, net of costs</h2>
<p class="muted">AvgNetR is the average result per trade in R (1R = the amount risked). Above 0 is profitable after costs.
Faded rows are not validated.</p>{_table(st.reset_index(), fade=lambda r: not r.Validated) if len(st) else 'No trades'}</section>
<section id="signals"><h2>Signals in the last session ({ctx['last_session']})</h2><p class="muted">{live_note}</p>
{_table(sig[sig_cols].head(80), fade=lambda r: not r.Validated) if len(sig) else '<p>No signals.</p>'}
<p class="muted">Showing up to 80 of {len(sig)}; the Excel file has all of them.</p></section>
<section id="watch"><h2>{"Today's" if ctx['live'] else "Next-session"} watchlist</h2><p class="muted">Ranked by compression (narrow CPR, NR7, inside day), volatility,
trend strength and each stock's own backtest result. Triggers are previous-day high and low; stops are 0.3× daily ATR.
For ORB entries, wait for the 09:15–09:30 range.</p>{_table(wl.head(30)[wl_cols])}</section>
<section id="charts"><h2>Top watchlist: 5-minute charts with VWAP, opening range, PDH/PDL and CPR</h2>{''.join(cards)}</section>
<section id="rules"><h2>Rules used</h2><ul>
<li>No entries before 09:30 or after 14:45. All positions closed at 15:15. One trade per setup per stock per day.</li>
<li>Fill at the next 5-minute bar's open. Stop is at least 1×ATR(5m) away. If a bar touches both stop and target, the stop counts as hit first.</li>
<li>Target: the next pivot, PDH/PDL or Camarilla level giving at least 1.5R, otherwise 2R. Reversion trades target VWAP; gap fills target the previous close.</li>
<li>Costs per round trip: brokerage the lower of ₹20 or 0.03% per order, STT 0.025% on sells, exchange 0.00297%, SEBI ₹10/cr, stamp 0.003% on buys, GST 18%, plus 3 bps slippage per side.</li>
<li>Position size = ₹{a.risk:,.0f} ÷ risk per share, capped by ₹{a.capital:,.0f} × 5 MIS leverage.</li></ul></section>
</main><footer>Data: Yahoo Finance 5-minute bars (can be delayed or have gaps). Not investment advice. Verify levels and prices on your trading terminal.</footer>
<script>const FIGS={json.dumps(figs)};
document.querySelectorAll('details[data-fig]').forEach(d=>d.addEventListener('toggle',()=>{{const id=d.dataset.fig,el=document.getElementById(id);
if(d.open&&!el.dataset.done){{const f=FIGS[id];if(matchMedia('(prefers-color-scheme: dark)').matches){{f.layout.template=undefined;
Object.assign(f.layout,{{paper_bgcolor:'#1e1e1c',plot_bgcolor:'#1e1e1c',font:{{color:'#ececea'}}}});}}
Plotly.newPlot(el,f.data,f.layout,{{responsive:true,displaylogo:false}});el.dataset.done=1;}}}}));</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--risk", type=float, default=1000, help="₹ risk per trade")
    ap.add_argument("--capital", type=float, default=100000)
    ap.add_argument("--min-turnover", type=float, default=50, help="min 20-day avg turnover, ₹ crore")
    ap.add_argument("--min-atr", type=float, default=1.2, help="min daily ATR %% of price")
    ap.add_argument("--charts", type=int, default=12)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()

    tickers = [to_ticker(s) for sec in SECTORS.values() for s in sec]
    print("[1/5] Daily data…")
    daily = get_prices(tickers + [BENCHMARK], refresh=a.refresh)
    nd = daily.pop(BENCHMARK)
    liquid = [t for t, df in daily.items()
              if (df.Close * df.Volume).tail(20).mean() / 1e7 >= a.min_turnover]
    print(f"[2/5] 5-minute data for {len(liquid)} liquid stocks…")
    intra = get_intraday(liquid, refresh=a.refresh)

    tuned = json.loads(TUNED.read_text()) if TUNED.exists() else None
    tparams = {s: v["params"] for s, v in tuned["setups"].items()} if tuned else {}
    tvalid = {s: v["validated"] for s, v in tuned["setups"].items()} if tuned else {}

    print("[3/5] Scanning & backtesting setups (default and tuned rules)…")
    base_trades, all_trades, feats = [], [], {}
    for t, df in intra.items():
        tr, f = scan_stock(t, df, daily.get(t), None, a.risk, a.capital, nifty=nd)
        feats[t] = f
        if len(tr):
            base_trades.append(tr)
        if tparams:
            tr2, _ = scan_stock(t, df, daily.get(t), tparams, a.risk, a.capital, nifty=nd)
            if len(tr2):
                all_trades.append(tr2)
    base = pd.concat(base_trades, ignore_index=True)
    trades = pd.concat(all_trades, ignore_index=True) if all_trades else base
    stats = setup_stats(base)
    def status(v):
        if v["validated"]:
            return "Validated"
        if v["test"]["n"] == 0 and v["params"].get("market") and v["train"]["avgR"] > 0:
            return "Waiting: needs NIFTY " + ("downtrend" if "Short" in v.get("_s", "") else "uptrend")
        return "Rejected"
    tuned_tbl = pd.DataFrame([
        dict(Setup=s, Status=status({**v, "_s": s}), Window=v["params"]["window"],
             StockTrend=v["params"]["trend"], NiftyTrend=v["params"].get("market", False),
             MinRVOL=v["params"]["rvol"], StopATR=v["params"]["stop_atr"], Target=v["params"]["target"],
             TrainTrades=v["train"]["n"], TrainAvgR=v["train"]["avgR"], TestTrades=v["test"]["n"],
             TestAvgNetR=v["test"]["avgR"], TestWin=v["test"]["win"], TestPF=v["test"]["pf"],
             Robust=v["robust_share"], Validated=v["validated"])
        for s, v in tuned["setups"].items()]) if tuned else pd.DataFrame()
    if len(tuned_tbl):
        tuned_tbl["_o"] = tuned_tbl.Status.map({"Validated": 0}).fillna(
            tuned_tbl.Status.str.startswith("Waiting").map({True: 1, False: 2}))
        tuned_tbl = tuned_tbl.sort_values(["_o", "TestAvgNetR", "TrainAvgR"], ascending=[True, False, False]).drop(columns="_o")
    last_session = max(f.date.iloc[-1] for f in feats.values())
    n_days = len({d for f in feats.values() for d in f.date.unique()})

    sig = trades[trades.Date == last_session].copy()
    sig["Validated"] = sig.Setup.map(tvalid).fillna(False).astype(bool)
    sig["Live"] = sig.ExitWhy == "open"
    sig = sig.sort_values(["Live", "Validated", "SignalTime"], ascending=[False, False, False])

    live = market_open_now()
    print("[4/5] Watchlist…")
    done = base.dropna(subset=["NetR"])
    edge = done.groupby("Ticker").NetR.agg(Trades="count", AvgNetR="mean")
    today = datetime.now(IST).date()
    use = {}
    for t in feats:
        if t in daily:
            df = daily[t]
            # during market hours drop today's unfinished candle → levels for *today*
            use[t] = df[df.index.date < today] if live else df
    wl = next_session_watchlist(use, edge, a.min_turnover, a.min_atr)
    nx = nd.iloc[-1]
    nifty = dict(close=nx.Close, pdh=nx.High, pdl=nx.Low,
                 bias="Up" if nx.Close > ema(nd.Close, 20).iloc[-1] else "Down")

    ctx = dict(stats=stats, tuned=tuned, tuned_tbl=tuned_tbl, signals=sig, watch=wl, nifty=nifty, args=a, feats=feats,
               chart_rows=wl.head(a.charts), last_session=last_session, n_stocks=len(feats),
               n_days=n_days, live=live)
    out = Path(__file__).parent / "reports"
    out.mkdir(exist_ok=True)
    base = out / f"daytrade_{datetime.now(IST):%Y-%m-%d_%H%M}"
    base.with_suffix(".html").write_text(build_html(ctx), encoding="utf-8")
    with pd.ExcelWriter(base.with_suffix(".xlsx"), engine="openpyxl") as xw:
        if len(tuned_tbl):
            tuned_tbl.to_excel(xw, sheet_name="Tuned setups (walk-forward)", index=False)
        stats.to_excel(xw, sheet_name="Default setup edge")
        sig.to_excel(xw, sheet_name="Last session signals", index=False)
        wl.to_excel(xw, sheet_name="Next-session watchlist", index=False)
        trades.to_excel(xw, sheet_name="All backtest trades", index=False)

    print("[5/5] Done\n")
    pd.set_option("display.width", 200)
    print(stats.to_string())
    print(f"\nSignals {last_session}: {len(sig)} ({int(sig.Validated.sum())} validated)")
    print(wl.head(10)[["Ticker", "Bias", "Score", "ATR_pct", "CPR_width_pct", "LongTrigger", "ShortTrigger"]].to_string(index=False))
    print(f"\nDashboard: {base.with_suffix('.html')}")
    if not a.no_open:
        webbrowser.open(base.with_suffix(".html").resolve().as_uri())


if __name__ == "__main__":
    main()
