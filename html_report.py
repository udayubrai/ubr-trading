"""Builds a self-contained HTML dashboard (no server needed) from a screener result."""
import html
import json
from datetime import datetime

from charts import trade_chart
from screener import MODES

PLAN = ["Ticker", "Close", "Score", "AI_Prob", "Setup", "Entry", "StopLoss", "Target1", "Target2",
        "RiskPct", "RR_T2", "TimeExit", "RSI", "ADX", "VolRatio", "RS_vs_Nifty%", "PE", "ROE%"]
HEAD = {"AI_Prob": "AI win %", "StopLoss": "Stop", "Target1": "T1", "Target2": "T2",
        "RiskPct": "Risk %", "RR_T2": "R:R", "TimeExit": "Review by", "VolRatio": "Vol×",
        "RS_vs_Nifty%": "RS vs Nifty %"}


def _fmt(v):
    if v is None or (isinstance(v, float) and v != v):
        return "–"
    if isinstance(v, float):
        return f"{v:,.2f}"
    return html.escape(str(v))


def _table(df, cols):
    th = "".join(f"<th>{HEAD.get(c, c)}</th>" for c in cols)
    rows = []
    for _, r in df.iterrows():
        tds = "".join(
            f'<td class="score"><span style="--w:{r[c]}%">{r[c]:.1f}</span></td>' if c == "Score"
            else f"<td>{_fmt(r[c])}</td>" for c in cols)
        cls = "" if r.get("Eligible", True) else ' class="flag"'
        rows.append(f"<tr{cls}>{tds}</tr>")
    return f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def build(res) -> str:
    s, reg, picks, ai = res["settings"], res["regime"], res["picks"], res["ai"]
    cfg = MODES[s.mode]
    figs, sections, nav = {}, [], []
    order = [x for x in res["sectors"].index if x in set(picks.Sector)]
    for i, sec in enumerate(order):
        sp = picks[picks.Sector == sec]
        sid = f"s{i}"
        nav.append(f'<a href="#{sid}">{html.escape(sec)}</a>')
        cards = []
        for j, (_, r) in enumerate(sp.iterrows()):
            fid = f"f{i}_{j}"
            figs[fid] = json.loads(trade_chart(res["frames"][r.Ticker], r).to_json())
            why = "".join(f"<li>{html.escape(w)}</li>" for w in r.Why.split("; ") if w)
            brk = " · ".join(f"{k} <b>{r[k]}</b>" for k in
                             ["Trend", "Momentum", "Volume", "Setup", "RelStrength", "Fundamental"])
            flag = f'<span class="badge warn">⚠ {html.escape(r.Flags)}</span>' if r.Flags else \
                   '<span class="badge ok">Eligible</span>'
            cards.append(f"""
<details data-fig="{fid}"><summary><b>{html.escape(r.Ticker)}</b> {html.escape(str(r.Name))}
 <span class="badge">{r.Setup}</span> <span class="badge">Score {r.Score}</span> {flag}</summary>
<div class="plan"><div>
<p><b>Entry:</b> {html.escape(r.EntryNote)}<br><b>Stop-loss:</b> {r.StopLoss} ({r.RiskPct}% risk)<br>
<b>Target 1:</b> {r.Target1}<br><b>Target 2:</b> {r.Target2} (R:R {r.RR_T2})<br>
<b>Next resistance:</b> {_fmt(r.Resistance)}<br><b>Exit rule:</b> {html.escape(r.ExitRule)}<br>
<b>Time exit / review by:</b> {r.TimeExit}</p>
<p class="muted">{brk}</p><b>Why it qualified</b><ul>{why}</ul></div>
<div class="chart" id="{fid}"></div></div></details>""")
        avg = res["sectors"].loc[sec, "AvgScore"]
        sections.append(f'<section id="{sid}"><h2>{html.escape(sec)} <small>avg score {avg}</small></h2>'
                        f'{_table(sp, PLAN)}{"".join(cards)}</section>')

    sec_tbl = res["sectors"].reset_index()
    ai_txt = (f"Out-of-sample AUC <b>{ai['oos_auc']}</b> · top-10% win rate "
              f"<b>{ai['top_decile_win_rate']*100:.0f}%</b> vs base {ai['base_win_rate']*100:.0f}% "
              f"(test period from {ai['test_from']})") if ai else "AI model disabled"
    regime_cls = {"Bullish": "ok", "Bearish": "bad"}.get(reg["state"], "warn")
    missing = f"<p class='muted'>No data for: {', '.join(res['missing'])}</p>" if res["missing"] else ""

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Swing Screener · {s.mode} · {reg['asof']}</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
:root{{--bg:#f7f7f5;--card:#fff;--fg:#1c1c1a;--mut:#6b6b66;--bd:#e4e4df;--acc:#2563eb;--ok:#15803d;--warn:#b45309;--bad:#b91c1c}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151513;--card:#1e1e1c;--fg:#ececea;--mut:#9a9a94;--bd:#33332f;--acc:#60a5fa;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171}}}}
*{{box-sizing:border-box}}body{{margin:0;font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--fg)}}
header{{padding:20px 28px;border-bottom:1px solid var(--bd);background:var(--card)}}h1{{margin:0 0 4px;font-size:22px}}
.muted{{color:var(--mut)}}main{{max-width:1400px;margin:0 auto;padding:20px 28px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:16px 0}}
.kpi{{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:12px 14px}}.kpi b{{font-size:20px;display:block}}
nav{{position:sticky;top:0;background:var(--bg);padding:10px 0;display:flex;flex-wrap:wrap;gap:6px;z-index:5;border-bottom:1px solid var(--bd)}}
nav a{{padding:5px 10px;border:1px solid var(--bd);border-radius:999px;text-decoration:none;color:var(--fg);background:var(--card);font-size:13px}}
nav a:hover{{border-color:var(--acc)}}section{{margin:28px 0}}h2{{font-size:18px;margin:0 0 10px}}h2 small{{font-weight:400;color:var(--mut);font-size:13px}}
.tw{{overflow-x:auto;background:var(--card);border:1px solid var(--bd);border-radius:10px}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}th,td{{padding:7px 10px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--bd)}}
th:first-child,td:first-child,td:nth-child(5),th:nth-child(5){{text-align:left}}th{{font-weight:600;color:var(--mut);font-size:12px}}
tr.flag td{{opacity:.55}}td.score span{{display:inline-block;min-width:70px;background:linear-gradient(90deg,color-mix(in srgb,var(--acc) 25%,transparent) var(--w),transparent var(--w));border-radius:4px;padding:0 6px}}
details{{background:var(--card);border:1px solid var(--bd);border-radius:10px;margin:8px 0;padding:10px 14px}}summary{{cursor:pointer}}
.badge{{display:inline-block;font-size:12px;padding:1px 8px;border-radius:999px;border:1px solid var(--bd);margin-left:4px;color:var(--mut)}}
.badge.ok{{color:var(--ok);border-color:var(--ok)}}.badge.warn{{color:var(--warn);border-color:var(--warn)}}.badge.bad{{color:var(--bad);border-color:var(--bad)}}
.plan{{display:grid;grid-template-columns:minmax(280px,1fr) 2.2fr;gap:16px;margin-top:10px}}@media(max-width:900px){{.plan{{grid-template-columns:1fr}}}}
.chart{{min-height:600px}}footer{{padding:30px 28px;color:var(--mut);font-size:12px}}
</style></head><body>
<header><h1>NSE / BSE Swing Screener: {s.mode} picks</h1>
<div class="muted">Generated {datetime.now():%d %b %Y %H:%M} · price data as of {reg['asof']} · {s.exchange} feed ·
horizon {cfg['horizon']} trading days · educational tool, not investment advice</div></header>
<main>
<div class="kpis">
<div class="kpi">NIFTY 50<b>{reg['close']:,.2f}</b><span class="badge {regime_cls}">{reg['state']}</span></div>
<div class="kpi">NIFTY RSI / ADX<b>{reg['rsi']} / {reg['adx']}</b></div>
<div class="kpi">Eligible picks<b>{int(picks.Eligible.sum())} / {len(picks)}</b></div>
<div class="kpi">AI model<span class="muted" style="display:block">{ai_txt}</span></div>
</div>
{'' if reg['state'] == 'Bullish' else f"<p class='badge warn'>Market regime is {reg['state']}: size down and favour only eligible, high-score setups.</p>"}
{missing}
<nav>{''.join(nav)}<a href="#sectors">Sector strength</a><a href="#method">Method</a></nav>
{''.join(sections)}
<section id="sectors"><h2>Sector strength</h2>{_table(sec_tbl, list(sec_tbl.columns))}</section>
<section id="method"><h2>Method</h2><p>Score = {(1-s.ai_weight)*100:.0f}% rules + {s.ai_weight*100:.0f}% AI probability.
Rules (100 pts): Trend 25 (EMA 21/50/200 stack, EMA200 slope, Supertrend, weekly EMA10/30) · Momentum 20 (RSI, MACD, ADX/DMI, Stoch-RSI) ·
Volume 15 (surge vs 20-day average, OBV, MFI, up-volume share) · Setup 10 (liquidity sweep, Bollinger squeeze, 52-week high, EMA21 pullback) ·
Relative strength 10 (vs NIFTY) · Fundamentals 20 (ROE, D/E, revenue and EPS growth, P/E).
The AI is a gradient-boosting model trained on 3 years of this universe; it predicts whether price hits +{cfg['label_target']}×ATR before
−{cfg['stop_mult']}×ATR within {cfg['horizon']} days. Stop = {cfg['stop_mult']}×ATR or just under swing support; T1 = {cfg['t1_r']}R, T2 = {cfg['t2_r']}R.
Rows that are faded failed a hard filter (liquidity &lt; ₹{s.min_turnover_cr} cr, below EMA200, RSI &gt; {s.max_rsi}, or a downtrend).</p></section>
</main><footer>Data: Yahoo Finance end-of-day (adjusted). Verify prices with your broker before trading. Not investment advice.</footer>
<script>
const FIGS = {json.dumps(figs)};
const dark = matchMedia('(prefers-color-scheme: dark)').matches;
document.querySelectorAll('details[data-fig]').forEach(d => d.addEventListener('toggle', () => {{
  const id = d.dataset.fig, el = document.getElementById(id);
  if (d.open && !el.dataset.done) {{
    const f = FIGS[id];
    if (dark) {{ f.layout.template = undefined; Object.assign(f.layout, {{paper_bgcolor:'#1e1e1c', plot_bgcolor:'#1e1e1c', font:{{color:'#ececea'}}}}); }}
    Plotly.newPlot(el, f.data, f.layout, {{responsive:true, displaylogo:false}});
    el.dataset.done = 1;
  }}
}}));
</script></body></html>"""
