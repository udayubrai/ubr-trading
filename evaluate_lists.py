"""Evaluate every stock in your UBR Desk watchlists against the Quality Accumulator rules.

  C:\\venvs\\swing\\Scripts\\python.exe evaluate_lists.py            (about 1-2 minutes)

For each stock: its long-run compounder rank against the NIFTY 500, trend, dip level, liquidity, fundamentals and
price limit, then one verdict:
  BUY        on the top-20 watchlist today: starter unit (+ dip units if it is already 10/20/30% below its high)
  NEAR       rank 21-40: one step away; it becomes a BUY if it climbs into the top 20 at a quarterly review
  WAIT       scored, above its 200-day average, but not near the top
  AVOID      rank outside 40 and below its 200-day average (the rule would sell it if you held it)
  NO SCORE   under 3 years of history, under ₹5 cr traded a day, SME lot-traded, or above the ₹5,000 price limit
Writes reports/lists_<date>.html and cache/desk/rules.json (shown as the "Rules" column in UBR Desk).
Educational tool, not investment advice.
"""
import json
import webbrowser
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import accumulate as A
from data import get_prices
from invest import IST, fundamentals_ok

ROOT = Path(__file__).parent
STORE = ROOT / "desk_data.json"
RULES = ROOT / "cache" / "desk" / "rules.json"


def watchlist_items() -> pd.DataFrame:
    st = json.loads(STORE.read_text(encoding="utf-8"))
    rows = [dict(Folder=f["name"], List=l["name"], Ticker=i["t"]) for f in st["folders"] for l in f["lists"]
            for i in l["items"] if not i["t"].startswith("^")]
    return pd.DataFrame(rows)


def add_prices(P: dict, tickers: list[str]) -> dict:
    extra = [t for t in tickers if t not in P["close"].columns]
    if extra:
        px = get_prices(extra, period="10y")
        idx = P["close"].index
        for t, df in px.items():
            df = df.reindex(idx)
            for k, col in [("open", "Open"), ("high", "High"), ("low", "Low"), ("close", "Close"), ("volume", "Volume")]:
                P[k][t] = df[col].ffill(limit=5) if k == "close" else df[col]
    return P


def evaluate(tickers: list[str], p: A.AParams = A.AParams()) -> pd.DataFrame:
    P, nifty = A.load()
    P = add_prices(P, tickers)
    S = A.compounder(P, p.max_price, p.skip_n200)       # the real watchlist: mid & small caps with shares ≤ ₹5,000
    S_all = A.compounder(P, 1e12, p.skip_n200)          # rank for information, whatever the price
    S_any = A.compounder(P, 1e12, False)                # rank among all NIFTY 500 stocks, for NIFTY 200 names
    c, i = P["close"], len(P["close"].index) - 1
    F = fundamentals_ok([t for t in tickers if t in c.columns])
    rows = []
    for t in tickers:
        has = t in c.columns and c[t].notna().sum() > 30
        g = (lambda k, SS=S: SS[k][t].iloc[i] if has else np.nan)
        px = c[t].iloc[i] if has else np.nan
        sma = S["sma200"][t].iloc[i] if has else np.nan
        above = (px / sma - 1) * 100 if np.isfinite(sma) else np.nan
        rank, rank_all, dd = g("rank"), g("rank", S_all), g("dd")
        fok, fnote = bool(F.FundOK.get(t, True)), F.FundNote.get(t, "")
        reached = int(sum(dd <= -L for L in p.levels)) if np.isfinite(dd) else 0
        months = c[t].notna().sum() / 21 if has else 0
        units, why = 0, ""
        if not has:
            v, why = "NO SCORE", "too little price history on Yahoo Finance to analyse"
        elif t in A.SME:
            v, why = "NO SCORE", "SME board: trades in fixed lots"
        elif p.skip_n200 and t in A.N200:
            v, why = "NO SCORE", "NIFTY 200 stock: your rule is mid & small caps only" + (f" (would rank {S_any['rank'][t].iloc[i]:.0f} among all 500)" if np.isfinite(S_any['rank'][t].iloc[i]) else "")
        elif px > p.max_price:
            v = "NO SCORE"
            why = f"share price ₹{px:,.0f} is above your ₹{p.max_price:,.0f} limit" + (f" (would rank {rank_all:.0f})" if np.isfinite(rank_all) else "")
        elif not np.isfinite(g("cagr3")):
            v, why = "NO SCORE", f"only {months:.0f} months of history (needs 3 years)"
        elif not g("turnover") >= A.MIN_TURNOVER_CR:
            v, why = "NO SCORE", f"trades only ₹{g('turnover'):.1f} cr a day (needs ₹{A.MIN_TURNOVER_CR:.0f} cr)"
        elif rank <= p.watch and fok:
            units = 1 + sum(p.units[:reached])
            v = "BUY"
            why = f"rank {rank:.0f}: on the top-{p.watch} watchlist" + (f"; {-dd * 100:.0f}% below its high, so {units} units" if reached else "; 1 starter unit")
        elif rank <= p.watch:
            v, why = "WAIT", f"rank {rank:.0f}, but fundamentals: {fnote}"
        elif rank <= 2 * p.watch:
            v, why = "NEAR", f"rank {rank:.0f}: needs the top {p.watch}"
        elif above >= 0:
            v, why = "WAIT", f"rank {rank:.0f}; trend still up (above its 200-day average)"
        else:
            v, why = "AVOID", f"rank {rank:.0f} and {-above:.0f}% below its 200-day average"
        rows.append(dict(Ticker=t, Name=A.NAME_OF.get(t, t), Cap=("N200 " if t in A.N200 else "") + A.CAP_OF.get(t, ""), Verdict=v, Why=why, Units=units,
                         Close=px, Rank=rank if np.isfinite(rank) else rank_all, CAGR3y=g("cagr3") * 100, Ret1y=g("r12") * 100,
                         FromHigh=dd * 100, AboveSMA200=above, RSI=g("rsi"), Turnover=g("turnover"),
                         ROE=F.ROE.get(t, np.nan), PE=F.PE.get(t, np.nan), FundOK=fok, FundNote=fnote,
                         Add1=g("hi252") * (1 - p.levels[0]), Add2=g("hi252") * (1 - p.levels[1]), Add3=g("hi252") * (1 - p.levels[2]),
                         Months=months))
    return pd.DataFrame(rows).set_index("Ticker")


ORDER = ["BUY", "NEAR", "WAIT", "AVOID", "NO SCORE"]


def build_html(W: pd.DataFrame, E: pd.DataFrame) -> str:
    from theme import esc, page, table

    def kpi(lab, v, sub, col):
        return f'<div class="kpi" style="--kc:{col}"><span>{lab}</span><b>{v}</b><small>{sub}</small></div>'
    col = {"BUY": "#15803d", "NEAR": "#0e7490", "WAIT": "#d97706", "AVOID": "#b91c1c", "NO SCORE": "#64748b"}
    cnt = E.Verdict.value_counts()
    k = "".join(kpi(v, int(cnt.get(v, 0)), {"BUY": "top-20 compounders", "NEAR": "rank 21-40", "WAIT": "trend up, rank low",
                                            "AVOID": "broken trend", "NO SCORE": "too new / pricey / thin"}[v], col[v]) for v in ORDER)
    cols = ["Ticker", "Name", "Cap", "Verdict", "Why", "Close", "Rank", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200", "RSI",
            "Turnover", "ROE", "PE", "Add1", "Add2", "Add3"]

    def tbl(df):
        d = df.reset_index().assign(Ticker=lambda x: x.Ticker.str.replace(r"\.(NS|BO)$", "", regex=True),
                                    Verdict=lambda x: x.Verdict.map(lambda v: {"BUY": "BUY", "AVOID": "SELL-ZONE: AVOID"}.get(v, "HOLD: " + v) if v != "BUY" else v))
        d["_o"] = df.reset_index().Verdict.map(ORDER.index).values
        d = d.sort_values(["_o", "Rank"])
        return table(d[cols].round(1), cols, pill_col="Verdict", signed=("CAGR3y", "Ret1y", "FromHigh", "AboveSMA200"), nd=1)
    top = E[E.Verdict.isin(["BUY", "NEAR"])].sort_values("Rank")
    best = "".join(f'<span class="tag" style="--tc:{col[r.Verdict]}">{esc(t.split(".")[0])} · rank {r.Rank:.0f}</span>' for t, r in top.iterrows())
    sections = []
    for (f, l), g in W.groupby(["Folder", "List"], sort=False):
        sub = E.loc[list(dict.fromkeys(g.Ticker))]
        c = sub.Verdict.value_counts()
        sections.append(f"<section><h2>{esc(f)} › {esc(l)} <small>{len(sub)} stocks · " +
                        " · ".join(f"{v} {int(c.get(v, 0))}" for v in ORDER if c.get(v, 0)) + f"</small></h2>{tbl(sub)}</section>")
    num = ["Close", "Rank", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200", "RSI", "Turnover", "ROE", "PE", "Add1", "Add2", "Add3"]
    tips = {"Close": "last price ₹", "Rank": "1 = best compounder", "CAGR3y": "3-year growth %/yr", "Ret1y": "1-year return %",
            "FromHigh": "% from 52-week high (−20 = 20% below)", "AboveSMA200": "% above 200-day average", "RSI": "RSI 14",
            "Turnover": "₹ cr traded a day", "ROE": "return on equity %", "PE": "price / earnings", "Add1": "−10% add price",
            "Add2": "−20% add price", "Add3": "−30% add price"}
    fbox = "".join(f'<label title="{tips[c]}"><b>{c}</b><input type="number" step="any" data-col="{c}" data-op="min" placeholder="min">'
                   f'<input type="number" step="any" data-col="{c}" data-op="max" placeholder="max"></label>' for c in num)
    vchips = "".join(f'<button class="vchip on" data-v="{v}" style="--vc:{col[v]}">{v}</button>' for v in ORDER)
    filters = f"""<section class="flt"><h2>🔎 Filter & sort <small>click any column header to sort (again to reverse) ·
filters apply to every list below</small></h2>
<div class="vrow">{vchips}<input id="fq" placeholder="search symbol or name…"><button id="freset">Reset</button>
<span id="fcount" class="muted"></span></div>
<div class="presets"><span class="muted">Quick:</span>
<button data-p='{{"Rank":[null,20]}}'>Top 20</button>
<button data-p='{{"FromHigh":[null,-10],"Rank":[null,40]}}'>Dips ≥10% in top 40</button>
<button data-p='{{"AboveSMA200":[0,null],"RSI":[null,50]}}'>Uptrend, RSI &lt; 50</button>
<button data-p='{{"ROE":[15,null],"PE":[0,40]}}'>ROE ≥ 15, PE ≤ 40</button>
<button data-p='{{"Close":[null,1000]}}'>Price ≤ ₹1,000</button></div>
<div class="fgrid">{fbox}</div></section>
<style>
.flt .fgrid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px;margin-top:10px}}
.flt label{{display:grid;grid-template-columns:1fr 62px 62px;gap:4px;align-items:center;font-size:12px;background:var(--card);
  border:1px solid var(--line);border-radius:10px;padding:6px 8px}}
.flt input{{width:100%;padding:5px 6px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:inherit;font:inherit}}
.flt .vrow,.flt .presets{{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px}}
.flt #fq{{width:220px;width:auto;flex:0 1 240px}}
.flt button{{border:1px solid var(--line);background:var(--card);color:inherit;border-radius:999px;padding:5px 12px;cursor:pointer;font:inherit;font-size:12px}}
.flt .vchip{{border-color:var(--vc);color:var(--vc);opacity:.45}} .flt .vchip.on{{background:var(--vc);color:#fff;opacity:1}}
th.sortable{{cursor:pointer;user-select:none;white-space:nowrap}} th.sortable:hover{{text-decoration:underline}}
th[data-dir="asc"]::after{{content:" ▲"}} th[data-dir="desc"]::after{{content:" ▼"}}
</style>
<script>
window.addEventListener('DOMContentLoaded',()=>{{
const val=t=>{{const v=parseFloat(String(t).replace(/[₹,+%\s]/g,'').replace('−','-'));return isNaN(v)?null:v;}};
const VIDX=["BUY","NEAR","WAIT","AVOID","NO SCORE"];
const vOf=td=>{{const t=td.textContent.toUpperCase();return VIDX.find(v=>t.includes(v==="AVOID"?"AVOID":v))||"";}};
document.querySelectorAll('.tw table').forEach(tb=>{{
  const hs=[...tb.tHead.rows[0].cells];
  hs.forEach((th,ci)=>{{th.classList.add('sortable');th.onclick=()=>{{
    const dir=th.dataset.dir==='desc'?'asc':'desc';hs.forEach(h=>delete h.dataset.dir);th.dataset.dir=dir;
    const rows=[...tb.tBodies[0].rows],isV=th.textContent==='Verdict';
    const key=r=>isV?VIDX.indexOf(vOf(r.cells[ci])):val(r.cells[ci].textContent);
    const num=rows.some(r=>typeof key(r)==='number'&&key(r)!==null);
    rows.sort((a,b)=>{{let x=key(a),y=key(b);
      if(!num){{x=a.cells[ci].textContent;y=b.cells[ci].textContent;return dir==='asc'?x.localeCompare(y):y.localeCompare(x);}}
      if(x===null&&y===null)return 0;if(x===null)return 1;if(y===null)return -1;return dir==='asc'?x-y:y-x;}});
    rows.forEach(r=>tb.tBodies[0].appendChild(r));}};}});
}});
const box=document.querySelector('.flt');
function apply(){{
  const on=new Set([...box.querySelectorAll('.vchip.on')].map(b=>b.dataset.v)),q=box.querySelector('#fq').value.trim().toLowerCase();
  const lim=[...box.querySelectorAll('.fgrid input')].filter(i=>i.value!=='').map(i=>[i.dataset.col,i.dataset.op,+i.value]);
  let shown=0,total=0;const seen=new Set(),seenAll=new Set();
  document.querySelectorAll('.tw table').forEach(tb=>{{
    const H=[...tb.tHead.rows[0].cells].map(h=>h.textContent.replace(/ [▲▼]$/,''));const vi=H.indexOf('Verdict');if(vi<0)return;
    let n=0;
    [...tb.tBodies[0].rows].forEach(r=>{{
      const sym=r.cells[0].textContent;seenAll.add(sym);
      let ok=on.has(vOf(r.cells[vi]))&&(!q||r.textContent.toLowerCase().includes(q));
      for(const [c,op,x] of lim){{if(!ok)break;const ci=H.indexOf(c);if(ci<0)continue;const v=val(r.cells[ci].textContent);
        ok=v!==null&&(op==='min'?v>=x:v<=x);}}
      r.style.display=ok?'':'none';if(ok){{n++;seen.add(sym);}}
    }});
    const h2=tb.closest('section')?.querySelector('h2 .fc')||(()=>{{const s=tb.closest('section')?.querySelector('h2');if(!s)return null;
      const e=document.createElement('span');e.className='fc muted';e.style.marginLeft='8px';s.appendChild(e);return e;}})();
    if(h2)h2.textContent=lim.length||q||on.size<5?`· showing ${{n}}`:'';
  }});
  box.querySelector('#fcount').textContent=`${{seen.size}} of ${{seenAll.size}} stocks match`;
}}
box.addEventListener('input',apply);
box.querySelectorAll('.vchip').forEach(b=>b.onclick=()=>{{b.classList.toggle('on');apply();}});
box.querySelector('#freset').onclick=()=>{{box.querySelectorAll('input').forEach(i=>i.value='');box.querySelectorAll('.vchip').forEach(b=>b.classList.add('on'));apply();}};
box.querySelectorAll('.presets button').forEach(b=>b.onclick=()=>{{box.querySelectorAll('.fgrid input').forEach(i=>i.value='');
  for(const [c,[lo,hi]] of Object.entries(JSON.parse(b.dataset.p))){{
    if(lo!==null)box.querySelector(`input[data-col="${{c}}"][data-op="min"]`).value=lo;
    if(hi!==null)box.querySelector(`input[data-col="${{c}}"][data-op="max"]`).value=hi;}}apply();}});
apply();
}});
</script>"""
    body = f"""<div class="kpis">{k}</div>
<div class="banner">Each stock in your UBR Desk watchlists, checked with the Quality Accumulator rules: long-run compounder rank
against mid & small caps outside the NIFTY 200 (3-year CAGR, 12-month return ÷ volatility, consistency), share price ≤ ₹5,000, ≥ ₹5 cr traded a day,
3 years of history, basic fundamentals. A rules-based screen, not personal investment advice.</div>
<section><h2>⭐ Rule picks across all your lists</h2><div class="tags">{best or 'none today'}</div></section>
{filters}
<section><h2>📚 All your stocks <small>each stock once</small></h2>{tbl(E)}</section>
{''.join(sections)}
<section><h2>How to read it</h2><p class="muted">BUY = on today's top-20 watchlist (starter unit; more units if already 10/20/30% below
its 52-week high). NEAR = rank 21-40. WAIT = trend still up but ranked lower. AVOID = outside the top 40 and below its 200-day average.
NO SCORE = under 3 years listed, thinly traded, SME, or above the ₹5,000 price limit; these are judged on the chart only.
Add1/2/3 = prices for the −10/−20/−30% add levels. Rank = position among about 500 stocks (1 = best).</p></section>"""
    return page("Your watchlists vs the rules", "Watchlist check", f"generated {datetime.now(IST):%d %b %Y %H:%M} IST", body)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    W = watchlist_items()
    tick = list(dict.fromkeys(W.Ticker))
    print(f"{len(tick)} stocks in {W.groupby(['Folder', 'List']).ngroups} lists; scoring…")
    E = evaluate(tick)
    RULES.parent.mkdir(parents=True, exist_ok=True)
    RULES.write_text(json.dumps({t: dict(v=r.Verdict, why=r.Why, rank=None if not np.isfinite(r.Rank) else int(r.Rank))
                                 for t, r in E.iterrows()} | {"_date": datetime.now(IST).strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
    out = ROOT / "reports" / f"lists_{datetime.now(IST):%Y-%m-%d}.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(build_html(W, E), encoding="utf-8")
    for (f, l), g in W.groupby(["Folder", "List"], sort=False):
        sub = E.loc[list(dict.fromkeys(g.Ticker))].copy()
        sub["_o"] = sub.Verdict.map(ORDER.index)
        print(f"\n== {f} › {l}")
        print(sub.sort_values(["_o", "Rank"])[["Verdict", "Rank", "Close", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200", "RSI", "ROE", "Why"]]
              .round(1).to_string(max_colwidth=70))
    print(f"\nReport: {out}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
