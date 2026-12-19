"""UBR Trading: shared visual theme for every HTML report (sector colours, cards, filters, chart modal)."""
import html as _html
import json

import numpy as np

# Each sector: (accent colour, icon). Colours are dark enough for white text on both themes.
SECTOR_STYLE = {
    "Banking & Finance": ("#1d4ed8", "🏦"),
    "Information Technology": ("#6d28d9", "💻"),
    "Pharma & Healthcare": ("#047857", "💊"),
    "Automobile": ("#c2410c", "🚗"),
    "FMCG & Consumer": ("#be185d", "🛒"),
    "Energy, Oil & Gas": ("#a16207", "⚡"),
    "Metals & Mining": ("#475569", "⛏️"),
    "Capital Goods & Infra": ("#0e7490", "🏗️"),
    "Cement, Realty & Materials": ("#4d7c0f", "🏢"),
    "Chemicals & Telecom/Media": ("#9f1239", "🧪"),
}
HORIZON_COLOR = {"Days": "#0284c7", "Weeks": "#7c3aed", "Months": "#c026d3"}


def esc(v) -> str:
    return _html.escape(str(v))


def sc(sector: str) -> str:
    return SECTOR_STYLE.get(sector, ("#334155", "📈"))[0]


def icon(sector: str) -> str:
    return SECTOR_STYLE.get(sector, ("#334155", "📈"))[1]


def slug(s: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in str(s)).lower()


def fmt(v, nd=2) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "–"
    if isinstance(v, (bool, np.bool_)):
        return "✓" if v else "–"
    if isinstance(v, (int, np.integer)):
        return f"{v:,}"
    if isinstance(v, (float, np.floating)):
        return f"{v:,.{nd}f}"
    return esc(v)


def sector_badge(sector: str) -> str:
    return f'<span class="sbadge" style="--sc:{sc(sector)}" title="{esc(sector)}">{icon(sector)} {esc(sector)}</span>'


def score_ring(score: float, label: str = "score") -> str:
    s = max(0.0, min(100.0, float(score)))
    col = "#16a34a" if s >= 65 else "#d97706" if s >= 50 else "#64748b"
    return (f'<div class="ring" style="--p:{s:.0f};--rc:{col}"><b>{s:.0f}</b><small>{label}</small></div>')


def ladder(entry, stop, t1=None, t2=None, entry_label="Entry") -> str:
    """Coloured price ladder: Target(s) / Entry / Stop."""
    rows = []
    if t2:
        rows.append(f'<div class="rung t2"><span>Target 2</span><b>{fmt(t2)}</b></div>')
    if t1:
        rows.append(f'<div class="rung t1"><span>Target</span><b>{fmt(t1)}</b></div>')
    rows.append(f'<div class="rung en"><span>{entry_label}</span><b>{fmt(entry)}</b></div>')
    rows.append(f'<div class="rung sl"><span>Stop-loss</span><b>{fmt(stop)}</b></div>')
    return f'<div class="ladder">{"".join(rows)}</div>'


def pill(text: str) -> str:
    t = str(text)
    kind = ("sell" if t.startswith("SELL") else "raise" if "raise" in t else "hold" if t.startswith("HOLD")
            else "warn" if t.startswith("⚠") else "")
    return f'<span class="pill {kind}">{esc(t)}</span>'


def chips(sectors_with_counts: list[tuple[str, int]], search_placeholder="Search ticker or name…") -> str:
    c = ['<button class="chip on" data-filter="all" style="--sc:#0f172a">✨ All sectors</button>']
    for s, n in sectors_with_counts:
        c.append(f'<button class="chip" data-filter="{slug(s)}" style="--sc:{sc(s)}">{icon(s)} {esc(s)}'
                 f'<em>{n}</em></button>')
    return (f'<div class="filterbar"><div class="chips">{"".join(c)}</div>'
            f'<input class="search" type="search" placeholder="{esc(search_placeholder)}"></div>')


def table(df, cols, sector_col=None, fade=None, signed=(), pill_col=None, nd=2, raw=()) -> str:
    """Table whose rows carry data-sector / data-search so the filter bar works on them too."""
    th = "".join(f"<th>{esc(c)}</th>" for c in cols)
    body = []
    for _, r in df.iterrows():
        tds = []
        for c in cols:
            v = r[c]
            if c in raw:
                tds.append(f"<td>{v}</td>")
            elif sector_col and c == sector_col:
                tds.append(f"<td>{sector_badge(v)}</td>")
            elif pill_col and c == pill_col:
                tds.append(f"<td>{pill(v)}</td>")
            elif c in signed and isinstance(v, (int, float, np.floating)) and not np.isnan(v):
                tds.append(f'<td class="{"pos" if v > 0 else "neg" if v < 0 else ""}">{"+" if v > 0 else ""}'
                           f'{fmt(v, nd)}</td>')
            else:
                tds.append(f"<td>{fmt(v, nd)}</td>")
        sec = slug(r[sector_col]) if sector_col else ""
        search = esc(" ".join(str(r[c]) for c in cols[:3])).lower()
        cls = ' class="fade"' if fade is not None and fade(r) else ""
        body.append(f'<tr{cls} data-sector="{sec}" data-search="{search}">{"".join(tds)}</tr>')
    return (f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table></div>')


def page(title: str, kicker: str, subtitle: str, body: str, figs: dict | None = None) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<script src="https://unpkg.com/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js"></script><style>{CSS}</style></head><body>
<header class="brand"><div class="wrap">
<div class="logo"><span class="mark">UBR</span><span class="word">Trading&nbsp;Desk</span></div>
<div class="kicker">{esc(kicker)}</div><h1>{esc(title)}</h1><p>{subtitle}</p></div></header>
<main class="wrap">{body}</main>
<div id="modal" class="modal" hidden><div class="mbox"><button class="mclose" aria-label="Close">✕</button>
<h3 id="mtitle"></h3><div id="mchart"></div></div></div>
<footer class="wrap">UBR Trading Desk · data from Yahoo Finance (end of day, may lag) · educational tool, not investment advice.
Verify prices on your broker terminal before placing orders.</footer>
<script>const FIGS={json.dumps(figs or {})};{JS}</script></body></html>"""


CSS = r"""
:root{--bg:#f4f6fb;--card:#ffffff;--fg:#0f172a;--mut:#64748b;--bd:#e2e8f0;--soft:#f8fafc;
--up:#15803d;--down:#b91c1c;--warn:#b45309;--en:#1d4ed8;--shadow:0 1px 2px rgba(15,23,42,.06),0 4px 14px rgba(15,23,42,.06)}
@media (prefers-color-scheme:dark){:root{--bg:#0b1020;--card:#131a2e;--fg:#e8ecf6;--mut:#94a3b8;--bd:#24304d;--soft:#0f1629;
--up:#4ade80;--down:#f87171;--warn:#fbbf24;--en:#60a5fa;--shadow:0 1px 2px rgba(0,0,0,.4)}}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg)}
.wrap{max-width:1440px;margin:0 auto;padding:0 28px}
.brand{background:linear-gradient(120deg,#312e81 0%,#1d4ed8 35%,#0e7490 70%,#047857 100%);color:#fff;padding:22px 0 26px;
position:relative;overflow:hidden}
.brand:after{content:"";position:absolute;right:-80px;top:-80px;width:320px;height:320px;border-radius:50%;
background:radial-gradient(circle,rgba(255,255,255,.18),transparent 70%)}
.logo{display:flex;align-items:center;gap:8px;font-weight:700;letter-spacing:.3px}
.logo .mark{background:#fff;color:#1d4ed8;border-radius:8px;padding:2px 8px;font-size:15px}
.logo .word{font-size:15px;opacity:.95}
.kicker{margin-top:14px;font-size:12px;text-transform:uppercase;letter-spacing:1.5px;opacity:.8}
.brand h1{margin:2px 0 4px;font-size:28px;line-height:1.2}.brand p{margin:0;opacity:.88;max-width:1000px}
main{padding-top:18px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin:4px 0 18px}
.kpi{background:var(--card);border-radius:14px;padding:14px 16px;box-shadow:var(--shadow);border-top:4px solid var(--kc,#1d4ed8)}
.kpi span{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.6px}.kpi b{display:block;font-size:24px;margin:2px 0}
.kpi small{color:var(--mut)}
.filterbar{position:sticky;top:0;z-index:20;background:color-mix(in srgb,var(--bg) 92%,transparent);backdrop-filter:blur(8px);
padding:10px 0;display:flex;gap:12px;align-items:center;flex-wrap:wrap;border-bottom:1px solid var(--bd);margin-bottom:8px}
.chips{display:flex;gap:6px;flex-wrap:wrap;flex:1}
.chip{border:1.5px solid var(--sc);color:var(--sc);background:var(--card);border-radius:999px;padding:5px 12px;font:600 13px/1.3 inherit;
cursor:pointer;display:inline-flex;gap:6px;align-items:center;transition:.15s}
@media (prefers-color-scheme:dark){.chip{color:color-mix(in srgb,var(--sc) 55%,#fff);border-color:color-mix(in srgb,var(--sc) 70%,#fff)}}
.chip em{font-style:normal;background:var(--sc);color:#fff;border-radius:999px;padding:0 7px;font-size:11px}
.chip:hover{transform:translateY(-1px)}.chip.on{background:var(--sc);color:#fff;border-color:var(--sc)}.chip.on em{background:#fff;color:var(--sc)}
.search{border:1.5px solid var(--bd);background:var(--card);color:var(--fg);border-radius:10px;padding:8px 12px;min-width:240px;font:inherit}
section{margin:26px 0}
h2{font-size:20px;margin:0 0 4px}h2 small{font-weight:500;color:var(--mut);font-size:13px}.muted{color:var(--mut)}
.sechead{display:flex;align-items:center;gap:12px;padding:12px 16px;border-radius:14px;color:#fff;
background:linear-gradient(110deg,var(--sc),color-mix(in srgb,var(--sc) 55%,#000));box-shadow:var(--shadow)}
.sechead .ic{font-size:26px}.sechead h2{margin:0;color:#fff}.sechead .meta{margin-left:auto;display:flex;gap:16px;font-size:13px;opacity:.95}
.sechead .meta b{font-size:16px;display:block}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px;margin-top:12px}
.card{background:var(--card);border-radius:14px;box-shadow:var(--shadow);overflow:hidden;display:flex;flex-direction:column;
border:1px solid var(--bd);transition:.15s}
.card:hover{transform:translateY(-2px);box-shadow:0 8px 24px rgba(15,23,42,.12)}
.card .top{height:6px;background:linear-gradient(90deg,var(--sc),color-mix(in srgb,var(--sc) 40%,#fff))}
.card .body{padding:12px 14px;display:flex;flex-direction:column;gap:10px;flex:1}
.card .row1{display:flex;justify-content:space-between;align-items:flex-start;gap:8px}
.tick{font-size:18px;font-weight:800;letter-spacing:.2px}.nm{color:var(--mut);font-size:12px;line-height:1.3;max-width:160px}
.px{font-size:13px;color:var(--mut)}.px b{color:var(--fg);font-size:15px}
.ring{--p:50;--rc:#16a34a;width:58px;height:58px;border-radius:50%;flex:none;display:grid;place-items:center;align-content:center;text-align:center;
background:conic-gradient(var(--rc) calc(var(--p)*1%),color-mix(in srgb,var(--rc) 14%,var(--bd)) 0);position:relative}
.ring:before{content:"";position:absolute;inset:6px;border-radius:50%;background:var(--card)}
.ring b,.ring small{position:relative;line-height:1.05}.ring b{font-size:17px}.ring small{font-size:9px;color:var(--mut)}
.tags{display:flex;gap:5px;flex-wrap:wrap}
.tag{font-size:11.5px;font-weight:600;padding:2px 8px;border-radius:999px;background:color-mix(in srgb,var(--tc,#64748b) 14%,transparent);
color:var(--tc,#64748b);border:1px solid color-mix(in srgb,var(--tc,#64748b) 35%,transparent)}
@media (prefers-color-scheme:dark){.tag{color:color-mix(in srgb,var(--tc,#94a3b8) 50%,#fff)}}
.ladder{display:flex;flex-direction:column;gap:3px}
.rung{display:flex;justify-content:space-between;padding:4px 10px;border-radius:8px;font-size:13px}
.rung span{opacity:.85}.rung b{font-variant-numeric:tabular-nums}
.rung.t2{background:color-mix(in srgb,#15803d 22%,transparent);color:var(--up)}
.rung.t1{background:color-mix(in srgb,#15803d 12%,transparent);color:var(--up)}
.rung.en{background:color-mix(in srgb,#1d4ed8 13%,transparent);color:var(--en)}
.rung.sl{background:color-mix(in srgb,#b91c1c 12%,transparent);color:var(--down)}
.foot{display:flex;justify-content:space-between;align-items:center;font-size:12px;color:var(--mut);gap:6px;flex-wrap:wrap}
.btn{border:none;background:var(--sc,#1d4ed8);color:#fff;border-radius:8px;padding:6px 12px;font:600 12px inherit;cursor:pointer}
.btn:hover{filter:brightness(1.12)}
.why{font-size:12px;color:var(--mut);margin:0;padding-left:16px}.why li{margin:1px 0}
.card.flagged{opacity:.62}.card.flagged .top{background:repeating-linear-gradient(45deg,#94a3b8 0 6px,transparent 6px 12px)}
.sbadge{display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;vertical-align:middle;background:var(--sc);color:#fff;border-radius:999px;padding:1px 9px;font-size:12px;font-weight:600;white-space:nowrap}
.pill{display:inline-block;padding:2px 10px;border-radius:999px;font-weight:700;font-size:12px;background:color-mix(in srgb,#64748b 15%,transparent)}
.pill.sell{background:#b91c1c;color:#fff}.pill.hold{background:color-mix(in srgb,#15803d 18%,transparent);color:var(--up)}
.pill.raise{background:#d97706;color:#fff}.pill.warn{background:#7c2d12;color:#fff}
.tw{overflow-x:auto;background:var(--card);border-radius:14px;box-shadow:var(--shadow);border:1px solid var(--bd)}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:8px 10px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--bd)}
th{position:sticky;top:0;background:var(--soft);color:var(--mut);font-size:11.5px;text-transform:uppercase;letter-spacing:.4px}
th:nth-child(-n+3),td:nth-child(-n+3){text-align:left}tbody tr:hover{background:var(--soft)}
td.pos{color:var(--up);font-weight:700}td.neg{color:var(--down);font-weight:700}tr.fade td{opacity:.45}
.heat{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px}
.heat .h{border-radius:12px;padding:10px 12px;color:#fff;cursor:pointer;background:linear-gradient(120deg,var(--sc),color-mix(in srgb,var(--sc) 60%,#000));
box-shadow:var(--shadow);transition:.15s}.heat .h:hover{transform:translateY(-2px)}
.heat .h b{font-size:20px}.heat .bar{height:6px;border-radius:6px;background:rgba(255,255,255,.25);margin-top:6px}
.heat .bar i{display:block;height:100%;border-radius:6px;background:#fff}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;counter-reset:s}
.step{background:var(--card);border-radius:14px;padding:14px 16px 14px 56px;position:relative;box-shadow:var(--shadow);border-left:5px solid var(--kc)}
.step:before{counter-increment:s;content:counter(s);position:absolute;left:14px;top:14px;width:30px;height:30px;border-radius:50%;
background:var(--kc);color:#fff;display:grid;place-items:center;font-weight:800}
.step h4{margin:0 0 4px;font-size:15px}.step p{margin:0;color:var(--mut);font-size:13px}
.banner{border-radius:12px;padding:12px 16px;margin:10px 0;background:color-mix(in srgb,#d97706 14%,var(--card));border:1px solid #d97706}
.banner.ok{background:color-mix(in srgb,#15803d 12%,var(--card));border-color:#15803d}
.banner.bad{background:color-mix(in srgb,#b91c1c 12%,var(--card));border-color:#b91c1c}
details.more{margin-top:10px}details.more summary{cursor:pointer;color:var(--en);font-weight:600}
.mbox.tvbox{background:#131722;color:#d1d4dc;width:min(1400px,100%);padding:10px 12px}
.mbox.tvbox .mclose{background:#2a2e39;color:#d1d4dc;border:0}.mbox.tvbox h3{display:none}
.tvbar{display:flex;align-items:center;gap:10px;padding:2px 44px 8px 4px;border-bottom:1px solid #2a2e39;font-size:14px}
.tvbar b{font-size:16px;color:#fff}.tvmut{color:#787b86;margin-right:auto}
.tvbar button{background:transparent;border:0;color:#d1d4dc;padding:4px 8px;border-radius:4px;cursor:pointer;font-size:13px}
.tvbar button:hover{background:#2a2e39}.tvbar button.on{color:#2962ff;background:rgba(41,98,255,.12)}
.tvwrap{position:relative;height:min(72vh,640px);margin-top:6px}
.tvleg{position:absolute;left:8px;top:6px;z-index:3;font-size:12.5px;line-height:1.55;pointer-events:none;color:#d1d4dc}
.tvleg .tvmut{margin:0 2px 0 8px}.tvleg .tvmut:first-of-type{margin-left:6px}
.modal{position:fixed;inset:0;background:rgba(2,6,23,.62);display:grid;place-items:center;z-index:50;padding:20px}
.modal[hidden]{display:none}.mbox{background:var(--card);border-radius:16px;width:min(1200px,100%);padding:16px 18px;position:relative;
max-height:95vh;overflow:auto}.mclose{position:absolute;right:12px;top:10px;border:none;background:var(--soft);color:var(--fg);
border-radius:8px;width:32px;height:32px;cursor:pointer;font-size:16px}.mbox h3{margin:0 0 8px}
.hidden{display:none!important}
footer{color:var(--mut);font-size:12px;padding:30px 28px 40px}
.ichart{height:420px;background:var(--card);border-radius:14px;border:1px solid var(--bd);padding:6px;margin-top:8px;box-shadow:var(--shadow)}
.ichart.short{height:260px}.ichart.tall{height:580px}
"""

JS = r"""
const dark=matchMedia('(prefers-color-scheme: dark)').matches;
let curSector='all',curQ='';
function applyFilter(){
  document.querySelectorAll('[data-sector]').forEach(el=>{
    const okS=curSector==='all'||el.dataset.sector===curSector;
    const okQ=!curQ||(el.dataset.search||'').includes(curQ);
    el.classList.toggle('hidden',!(okS&&okQ));
  });
  document.querySelectorAll('section[data-sector-section]').forEach(s=>{
    const any=s.querySelector('[data-sector]:not(.hidden)');
    s.classList.toggle('hidden',!any&&(curSector!=='all'||curQ));
  });
}
document.querySelectorAll('.chip').forEach(c=>c.addEventListener('click',()=>{
  document.querySelectorAll('.chip').forEach(x=>x.classList.remove('on'));c.classList.add('on');
  curSector=c.dataset.filter;applyFilter();window.scrollTo({top:document.querySelector('.filterbar').offsetTop-4,behavior:'smooth'});
}));
document.querySelectorAll('.heat .h').forEach(h=>h.addEventListener('click',()=>{
  const c=document.querySelector(`.chip[data-filter="${h.dataset.go}"]`);if(c)c.click();
}));
const s=document.querySelector('.search');if(s)s.addEventListener('input',()=>{curQ=s.value.trim().toLowerCase();applyFilter();});
const modal=document.getElementById('modal');
// ---- TradingView-style chart (TradingView Lightweight Charts, Apache-2.0)
let tvChart=null;
function closeTV(){if(tvChart){tvChart.remove();tvChart=null;}const b=document.querySelector('.mbox');if(b)b.classList.remove('tvbox');}
function openTV(d,title){
  if(d.c&&!d.ohlc){const r=d.c;
    d.ohlc=r.map(x=>({time:x[0],open:x[1],high:x[2],low:x[3],close:x[4]}));
    d.vol=r.map(x=>({time:x[0],value:x[5],color:x[4]>=x[1]?'rgba(8,153,129,.45)':'rgba(242,54,69,.45)'}));
    const src={};d.ind.forEach(l=>{if(l.v)src[l.id||l.name]=l.v;});
    d.lines=d.ind.map(l=>{const a=l.v||src[l.of].map(v=>v==null?null:Math.round(v*l.f*100)/100);
      return {...l,data:a.map((v,i)=>v==null?null:{time:r[i][0],value:v}).filter(Boolean)};});}
  const box=document.querySelector('.mbox');box.classList.add('tvbox');
  document.getElementById('mtitle').innerHTML='';modal.hidden=false;
  const el=document.getElementById('mchart');el.innerHTML='';
  const bar=document.createElement('div');bar.className='tvbar';
  bar.innerHTML=`<b>${d.symbol}</b><span class="tvmut">${d.name} · 1D · NSE</span>`+
    ['3M','6M','1Y','2Y','All'].map(r=>`<button data-r="${r}" ${r==='1Y'?'class="on"':''}>${r}</button>`).join('');
  const wrap=document.createElement('div');wrap.className='tvwrap';
  const leg=document.createElement('div');leg.className='tvleg';
  el.append(bar,wrap);wrap.append(leg);
  tvChart=LightweightCharts.createChart(wrap,{autoSize:true,
    layout:{background:{type:'solid',color:'#131722'},textColor:'#d1d4dc',fontSize:12,
      fontFamily:"-apple-system,BlinkMacSystemFont,'Trebuchet MS',Roboto,Ubuntu,sans-serif"},
    grid:{vertLines:{color:'rgba(42,46,57,.6)'},horzLines:{color:'rgba(42,46,57,.6)'}},
    crosshair:{mode:0,vertLine:{color:'#758696',style:3,labelBackgroundColor:'#2a2e39'},horzLine:{color:'#758696',style:3,labelBackgroundColor:'#2a2e39'}},
    rightPriceScale:{borderColor:'#2a2e39',scaleMargins:{top:.08,bottom:.22}},
    timeScale:{borderColor:'#2a2e39',rightOffset:6,barSpacing:6}});
  const cs=tvChart.addCandlestickSeries({upColor:'#089981',downColor:'#f23645',borderUpColor:'#089981',borderDownColor:'#f23645',wickUpColor:'#089981',wickDownColor:'#f23645'});
  cs.setData(d.ohlc);
  const vs=tvChart.addHistogramSeries({priceFormat:{type:'volume'},priceScaleId:'vol',lastValueVisible:false,priceLineVisible:false});
  tvChart.priceScale('vol').applyOptions({scaleMargins:{top:.82,bottom:0}});
  vs.setData(d.vol);
  const lines=d.lines.map(l=>{const s=tvChart.addLineSeries({color:l.color,lineWidth:l.width||1,lineStyle:l.style||0,
      priceLineVisible:false,lastValueVisible:true,crosshairMarkerVisible:false,title:''});s.setData(l.data);return [l,s];});
  (d.levels||[]).forEach(v=>cs.createPriceLine({price:v.price,color:v.color,lineWidth:1,lineStyle:2,axisLabelVisible:true,title:v.title}));
  if(d.markers&&d.markers.length)cs.setMarkers(d.markers);
  const fmt=x=>x==null?'–':x.toLocaleString('en-IN',{maximumFractionDigits:2});
  function legend(p){
    const bar=p&&p.seriesData?p.seriesData.get(cs):null;const k=bar||d.ohlc[d.ohlc.length-1];
    const i=d.ohlc.findIndex(x=>x.time===k.time);const prev=i>0?d.ohlc[i-1].close:k.open;
    const ch=(k.close/prev-1)*100,col=ch>=0?'#089981':'#f23645';
    let h=`<div><b>${d.symbol}</b> <span class="tvmut">O</span><span style="color:${col}">${fmt(k.open)}</span> <span class="tvmut">H</span><span style="color:${col}">${fmt(k.high)}</span>
      <span class="tvmut">L</span><span style="color:${col}">${fmt(k.low)}</span> <span class="tvmut">C</span><span style="color:${col}">${fmt(k.close)}</span>
      <span style="color:${col}">${ch>=0?'+':''}${ch.toFixed(2)}%</span></div>`;
    lines.forEach(([l,s])=>{const v=p&&p.seriesData?p.seriesData.get(s):null;const val=v?v.value:(l.data.length?l.data[l.data.length-1].value:null);
      h+=`<div><span style="color:${l.color}">${l.name}</span> <span style="color:${l.color}">${fmt(val)}</span></div>`;});
    leg.innerHTML=h;}
  legend(null);tvChart.subscribeCrosshairMove(p=>legend(p&&p.time?p:null));
  const n=d.ohlc.length,span={'3M':63,'6M':126,'1Y':252,'2Y':504,'All':n};
  function setR(r){tvChart.timeScale().setVisibleLogicalRange({from:Math.max(0,n-span[r]),to:n+5});
    bar.querySelectorAll('button').forEach(b=>b.classList.toggle('on',b.dataset.r===r));}
  bar.querySelectorAll('button').forEach(b=>b.addEventListener('click',()=>setR(b.dataset.r)));setR('1Y');
}
function openChart(id,title){
  if(FIGS[id]&&FIGS[id].tv)return openTV(FIGS[id],title);
  const f=JSON.parse(JSON.stringify(FIGS[id]));
  if(dark){f.layout.template=undefined;Object.assign(f.layout,{paper_bgcolor:'#131a2e',plot_bgcolor:'#131a2e',font:{color:'#e8ecf6'}});}
  document.getElementById('mtitle').textContent=title;modal.hidden=false;
  Plotly.newPlot('mchart',f.data,f.layout,{responsive:true,displaylogo:false});
}
function themed(f){f=JSON.parse(JSON.stringify(f));
  if(dark){f.layout.template=undefined;Object.assign(f.layout,{paper_bgcolor:'#131a2e',plot_bgcolor:'#131a2e',font:{color:'#e8ecf6'}});}return f;}
document.querySelectorAll('[data-fig]').forEach(el=>{const f=themed(FIGS[el.dataset.fig]);
  Plotly.newPlot(el,f.data,f.layout,{responsive:true,displaylogo:false});});
document.querySelectorAll('[data-chart]').forEach(b=>b.addEventListener('click',()=>openChart(b.dataset.chart,b.dataset.title||'')));
modal.addEventListener('click',e=>{if(e.target===modal||e.target.classList.contains('mclose')){modal.hidden=true;closeTV();Plotly.purge('mchart');}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!modal.hidden){modal.hidden=true;closeTV();Plotly.purge('mchart');}});
"""
