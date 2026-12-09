"""Sector-picks dashboard (weekly / monthly screener): self-contained, colourful HTML, no server needed."""
import json
from datetime import datetime

from charts import trade_chart
from screener import MODES
from theme import chips, esc, fmt, icon, ladder, page, sc, score_ring, sector_badge, slug, table

TABLE_COLS = ["Ticker", "Name", "Sector", "Score", "AI_Prob", "Setup", "Entry", "StopLoss", "Target1", "Target2",
              "RiskPct", "RR_T2", "TimeExit", "RSI", "ADX", "VolRatio", "RS_vs_Nifty%", "Mansfield", "TrendTemplate",
              "Quality", "QualityNote", "QualityFlags", "PE", "ROE%", "Flags"]
SETUP_COLOR = {"Breakout": "#c2410c", "Pullback-to-EMA21": "#0e7490", "Trend-continuation": "#6d28d9"}


def _card(r, fid):
    tags = [f'<span class="tag" style="--tc:{SETUP_COLOR.get(r.Setup, "#475569")}">{esc(r.Setup)}</span>']
    if r.AI_Prob is not None and r.AI_Prob == r.AI_Prob:
        tags.append(f'<span class="tag" style="--tc:#7c3aed">🤖 AI {r.AI_Prob:.0f}%</span>')
    rs = r["RS_vs_Nifty%"]
    tags.append(f'<span class="tag" style="--tc:{"#15803d" if rs > 0 else "#b91c1c"}">RS {rs:+.1f}%</span>')
    if r.get("TrendTemplate"):
        tags.append('<span class="tag" style="--tc:#be185d">⭐ Minervini</span>')
    qv = r.get("Quality")
    if qv is not None and qv == qv:
        col = "#15803d" if qv >= 70 else "#d97706" if qv >= 50 else "#b91c1c"
        tags.append(f'<span class="tag" style="--tc:{col}" title="{esc(r.QualityNote)}">🏛 Quality {qv:.0f}</span>')
    if r.get("QualityFlags"):
        tags.append(f'<span class="tag" style="--tc:#b91c1c" title="{esc(r.QualityFlags)}">⚠ {esc(r.QualityFlags.split(";")[0])}</span>')
    if r.Flags:
        tags.append(f'<span class="tag" style="--tc:#b45309">⚠ {esc(r.Flags)}</span>')
    why = "".join(f"<li>{esc(w)}</li>" for w in r.Why.split("; ")[:4] if w)
    search = esc(f"{r.Ticker} {r.Name} {r.Sector} {r.Setup}").lower()
    return f"""<div class="card{' flagged' if r.Flags else ''}" style="--sc:{sc(r.Sector)}" data-sector="{slug(r.Sector)}"
data-search="{search}"><div class="top"></div><div class="body">
<div class="row1"><div><div class="tick">{esc(r.Ticker.replace('.NS', '').replace('.BO', ''))}</div>
<div class="nm">{esc(r.Name)}</div><div class="px">Close <b>₹{fmt(r.Close)}</b></div></div>{score_ring(r.Score)}</div>
<div class="tags">{''.join(tags)}</div>
{ladder(r.Entry, r.StopLoss, r.Target1, r.Target2)}
<div class="foot"><span>Risk {r.RiskPct}% · R:R {r.RR_T2} · review by {r.TimeExit}</span></div>
<ul class="why">{why}</ul>
<p class="muted" style="margin:0;font-size:12px">{esc(r.get("QualityNote", ""))}{" · Mansfield RS " + format(r.Mansfield, "+.1f") if r.get("Mansfield") == r.get("Mansfield") else ""}</p>
<div class="foot"><span>Trend {r.Trend} · Mom {r.Momentum} · Vol {r.Volume} · Fund {r.Fundamental}</span>
<button class="btn" data-chart="{fid}" data-title="{esc(r.Ticker)} · {esc(r.Setup)}">📈 Chart</button></div>
</div></div>"""


def build(res) -> str:
    s, reg, picks, ai = res["settings"], res["regime"], res["picks"], res["ai"]
    cfg = MODES[s.mode]
    order = [x for x in res["sectors"].index if x in set(picks.Sector)]
    sec = res["sectors"]
    figs, sections = {}, []
    for i, name in enumerate(order):
        sp = picks[picks.Sector == name]
        cards = []
        for j, (_, r) in enumerate(sp.iterrows()):
            fid = f"f{i}_{j}"
            figs[fid] = json.loads(trade_chart(res["frames"][r.Ticker], r).to_json())
            cards.append(_card(r, fid))
        row = sec.loc[name]
        sections.append(f"""<section data-sector-section id="{slug(name)}">
<div class="sechead" style="--sc:{sc(name)}"><span class="ic">{icon(name)}</span><h2>{esc(name)}</h2>
<div class="meta"><span><b>{row.AvgScore}</b>avg score</span><span><b>{int(row.Eligible)}/{int(row.Stocks)}</b>eligible</span>
<span><b>{row.Avg20D:+.1f}%</b>20-day</span><span><b>{row.AvgRS:+.1f}%</b>vs NIFTY</span></div></div>
<div class="grid">{''.join(cards)}</div></section>""")

    mx = max(sec.AvgScore.max(), 1)
    heat = "".join(
        f'<div class="h" data-go="{slug(n)}" style="--sc:{sc(n)}"><div>{icon(n)} {esc(n)}</div>'
        f'<b>{r.AvgScore}</b> <small>avg score · {r.Avg20D:+.1f}% 20D</small>'
        f'<div class="bar"><i style="width:{r.AvgScore / mx * 100:.0f}%"></i></div></div>'
        for n, r in sec.iterrows())
    counts = [(n, int((picks.Sector == n).sum())) for n in order]
    rot = ""
    if res.get("rrg") is not None and len(res["rrg"]):
        from rotation import latest, rrg_figure
        figs["rrg"] = json.loads(rrg_figure(res["rrg"]).to_json())
        qcol = {"Leading": "#15803d", "Improving": "#1d4ed8", "Weakening": "#d97706", "Lagging": "#b91c1c"}
        lt = latest(res["rrg"])
        tiles = "".join(f'<span class="tag" style="--tc:{qcol[r.Quadrant]}">{icon(n)} {esc(n)} · {r.Quadrant}</span>'
                        for n, r in lt.sort_values("RSR", ascending=False).iterrows())
        rot = (f'<section><h2>🔄 Sector rotation <small>5 weeks vs NIFTY · favour Leading / Improving sectors</small></h2>'
               f'<div class="tags">{tiles}</div><div class="ichart tall" data-fig="rrg"></div></section>')
    regime_col = {"Bullish": "#15803d", "Bearish": "#b91c1c"}.get(reg["state"], "#d97706")
    ai_txt = (f"<b>{ai['oos_auc']}</b><small>out-of-sample AUC · top-10% win {ai['top_decile_win_rate']*100:.0f}% "
              f"vs {ai['base_win_rate']*100:.0f}%</small>") if ai else "<b>off</b>"
    banner = "" if reg["state"] == "Bullish" else (
        f'<div class="banner bad">Market regime is <b>{reg["state"]}</b>. Use smaller positions and only eligible, high-score picks.</div>')
    table_view = (f'<details class="more"><summary>Show all picks as one table</summary>'
                  f'{table(picks, TABLE_COLS, sector_col="Sector", fade=lambda r: bool(r.Flags), signed=("RS_vs_Nifty%",))}'
                  f'</details>')
    body = f"""
<div class="kpis">
<div class="kpi" style="--kc:{regime_col}"><span>NIFTY 50</span><b>{reg['close']:,.0f}</b><small>{reg['state']} · RSI {reg['rsi']}</small></div>
<div class="kpi" style="--kc:#1d4ed8"><span>Picks</span><b>{int(picks.Eligible.sum())} / {len(picks)}</b><small>eligible (no warning flags)</small></div>
<div class="kpi" style="--kc:#7c3aed"><span>AI model</span>{ai_txt}</div>
<div class="kpi" style="--kc:#be185d"><span>Breadth</span><b>{reg.get('above200', '–')}%</b><small>above 200-DMA · {reg.get('new_highs', '–')} new highs / {reg.get('new_lows', '–')} lows</small></div>
<div class="kpi" style="--kc:#0e7490"><span>Horizon</span><b>{s.mode}</b><small>{cfg['horizon']} trading days · data {reg['asof']}</small></div>
</div>{banner}
<section><h2>Sector strength <small>click a sector to see only its stocks</small></h2><div class="heat">{heat}</div></section>
{rot}
{chips(counts)}
{''.join(sections)}
{table_view}
<section><h2>How stocks are scored</h2><p class="muted">Score = {(1 - s.ai_weight) * 100:.0f}% rules + {s.ai_weight * 100:.0f}% AI.
Rules (100 points): trend 25 (EMA 21/50/200 stack, Supertrend, weekly trend), momentum 20 (RSI, MACD, ADX), volume 15 (surge, OBV, MFI),
setup 10 (liquidity sweep, squeeze, 52-week high, EMA21 pullback), strength vs NIFTY 10, fundamentals 20 (ROE, debt, growth, P/E,
adjusted −5…+4 by the quality score: Piotroski F-Score, Altman Z'', Beneish M-Score, cash conversion, ROIC vs a 12% hurdle).
Stop-loss = {cfg['stop_mult']}×ATR or under swing support · Target = {cfg['t1_r']}R · Target 2 = {cfg['t2_r']}R.
Faded cards have a warning flag (low liquidity, below EMA200, overbought or downtrend).</p></section>"""
    sub = (f"Top {s.per_sector} per sector · {s.exchange} · generated {datetime.now():%d %b %Y %H:%M} · "
           f"price data up to {reg['asof']}")
    return page(f"{s.mode} sector swing picks", "Sector screener", sub, body, figs)
