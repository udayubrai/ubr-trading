"""UBR Momentum Rotation: daily report (run after 15:30 IST, takes ~1 minute).

  * tells you whether today is a rebalance day (every 10 NSE trading days)
  * checks your holdings (holdings.csv): HOLD or SELL, with each stock's current rank
  * on a rebalance day (or when you hold nothing yet) lists the BUYS for tomorrow's open with quantities
  * writes reports/orders_<date>.csv and a colourful dashboard

    python daily.py --capital 1000000
"""
import argparse
import json
import webbrowser
from dataclasses import asdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import momentum as M

ROOT = Path(__file__).parent
HOLDINGS = ROOT / "holdings.csv"
HCOLS = ["Ticker", "Qty", "BuyDate", "BuyPrice"]
SUMMARY = ROOT / "strategy_summary.json"
IST = timezone(timedelta(hours=5, minutes=30))


def market_open_now() -> bool:
    now = datetime.now(IST)
    return now.weekday() < 5 and time(9, 15) <= now.time() < time(15, 31)


def read_holdings() -> pd.DataFrame:
    if not HOLDINGS.exists():
        pd.DataFrame(columns=HCOLS).to_csv(HOLDINGS, index=False)
    h = pd.read_csv(HOLDINGS)
    if len(h):
        h["Ticker"] = [t if str(t).endswith((".NS", ".BO")) else f"{str(t).upper()}.NS" for t in h.Ticker]
    return h


def table_today(P, S, day) -> pd.DataFrame:
    c = P["close"].loc[day]
    df = pd.DataFrame({"Rank": S["rank"].loc[day], "Score": S["score"].loc[day], "Close": c,
                       "Ret6M%": S["r6"].loc[day] * 100, "Ret12M%": S["r12"].loc[day] * 100,
                       "Vol%": S["vol"].loc[day] * 100, "FromHigh%": (c / S["hi252"].loc[day] - 1) * 100,
                       "AboveSMA200%": (c / S["sma200"].loc[day] - 1) * 100, "TurnoverCr": S["turnover"].loc[day],
                       "Eligible": S["eligible"].loc[day]})
    df["Sector"] = df.index.map(M.SECTOR_OF)
    return df.sort_values(["Rank", "Score"], ascending=[True, False], na_position="last")


def plan(T: pd.DataFrame, hold: pd.DataFrame, p: M.Params, capital: float, rebalance_day: bool, regime_ok: bool):
    held = set(hold.Ticker) if len(hold) else set()
    rows = []
    for _, h in hold.iterrows():
        r = T.loc[h.Ticker] if h.Ticker in T.index else None
        if r is None:
            act, why = "CHECK", "no price data"
        elif not rebalance_day:
            act = "HOLD"
            why = ("⚠ lost trend: will be sold at the next rebalance unless it recovers" if not r.Eligible else
                   f"⚠ rank {r.Rank:.0f}: will be sold at the next rebalance unless it climbs into the top "
                   f"{int(p.buffer * p.n)}" if r.Rank > p.buffer * p.n else f"rank {r.Rank:.0f}")
        elif not r.Eligible:
            act, why = "SELL", "below 200-day average or >25% under its 52-week high"
        elif pd.isna(r.Rank) or r.Rank > p.buffer * p.n:
            act, why = "SELL", f"rank {r.Rank:.0f} is outside the top {int(p.buffer * p.n)}"
        else:
            act, why = "HOLD", f"rank {r.Rank:.0f} (keep while ≤ {int(p.buffer * p.n)})"
        close = float(r.Close) if r is not None else np.nan
        rows.append(dict(Ticker=h.Ticker, Sector=M.SECTOR_OF.get(h.Ticker, ""), Action=act, Why=why, Qty=int(h.Qty),
                         BuyDate=h.BuyDate, BuyPrice=float(h.BuyPrice), Close=close,
                         PnL=(close - h.BuyPrice) * h.Qty, PnLPct=(close / h.BuyPrice - 1) * 100,
                         Rank=None if r is None or pd.isna(r.Rank) else int(r.Rank)))
    H = pd.DataFrame(rows)
    buys = []
    if (rebalance_day or not held) and regime_ok:
        keep = [t for t in held if not (len(H) and (H.set_index("Ticker").Action.get(t) == "SELL"))]
        per_sec = pd.Series([M.SECTOR_OF.get(t, "") for t in keep]).value_counts().to_dict()
        alloc = capital / p.n
        for t, r in T[T.Eligible & T.Rank.notna()].iterrows():
            if len(keep) + len(buys) >= p.n:
                break
            if t in held or per_sec.get(r.Sector, 0) >= p.max_sector:
                continue
            qty = int(alloc // (r.Close * 1.01))
            if qty < 1:
                continue
            per_sec[r.Sector] = per_sec.get(r.Sector, 0) + 1
            buys.append(dict(Ticker=t, Sector=r.Sector, Rank=int(r.Rank), Close=r.Close, Limit=round(r.Close * 1.01, 1),
                             Qty=qty, Amount=round(qty * r.Close), **{k: r[k] for k in ("Ret6M%", "Ret12M%", "Vol%", "FromHigh%")}))
    return H, pd.DataFrame(buys)


def chart(P, S, t):
    import plotly.graph_objects as go
    c = P["close"][t].dropna().tail(260)
    f = go.Figure()
    f.add_scatter(x=c.index, y=c, name="Close", line=dict(color="#7c3aed", width=2))
    f.add_scatter(x=c.index, y=S["sma200"][t].reindex(c.index), name="200-day avg", line=dict(color="#d97706", dash="dot"))
    f.add_scatter(x=c.index, y=S["hi252"][t].reindex(c.index) * M.NEAR_HIGH, name="25% below 52w high (exit line)",
                  line=dict(color="#dc2626", dash="dash", width=1))
    f.update_layout(height=460, margin=dict(l=50, r=10, t=10, b=30), template="plotly_white", hovermode="x unified",
                    legend=dict(orientation="h", y=1.08))
    return json.loads(f.to_json())


def build_html(ctx) -> str:
    from theme import chips, esc, fmt, icon, page, sc, sector_badge, slug, table
    a, p, T, H, B, day = ctx["a"], ctx["p"], ctx["T"], ctx["H"], ctx["B"], ctx["day"]
    sm = ctx["summary"]
    figs = {}
    sells = H[H.Action == "SELL"] if len(H) else H
    reb_txt = ("TODAY — act at tomorrow's open" if ctx["reb"] else
               f"in {ctx['next']} trading day{'s' if ctx['next'] != 1 else ''}")

    def kpi(lab, v, sub, col):
        return f'<div class="kpi" style="--kc:{col}"><span>{lab}</span><b>{v}</b><small>{sub}</small></div>'
    k = "".join([
        kpi("NIFTY trend", "Up" if ctx["regime_ok"] else "Down", f"{ctx['nifty']:,.0f} vs 200-day {ctx['nifty200']:,.0f}",
            "#15803d" if ctx["regime_ok"] else "#b91c1c"),
        kpi("Rebalance", "Today" if ctx["reb"] else f"in {ctx['next']}d", f"every {p.rebalance} trading days", "#7c3aed"),
        kpi("Your holdings", f"{len(H)} / {p.n}", f"{len(sells)} to sell", "#d97706"),
        kpi("New buys", f"{len(B)}", f"₹{B.Amount.sum():,.0f}" if len(B) else "none today", "#1d4ed8"),
        kpi("Backtest", f"{sm.get('cagr', '–')}% / yr" if sm else "run backtest.py",
            f"NIFTY {sm.get('nifty_cagr')}% · last 12m {sm.get('last12'):+}%" if sm else "", "#0e7490"),
    ])
    banner = "" if ctx["regime_ok"] else ('<div class="banner bad"><b>NIFTY is below its 200-day average.</b> No new buys. '
                                         'Keep holdings while they stay in the top ranks; sells still happen on rebalance days.</div>')
    if not len(H):
        steps_note = ("You hold nothing yet: the buys below are your <b>starting portfolio</b>. Buy them at tomorrow's open, "
                      "then add each fill to <code>holdings.csv</code> (or run <code>python record.py buy TICKER QTY PRICE</code>).")
    elif ctx["reb"]:
        steps_note = "Rebalance day: sell the SELL rows at tomorrow's open first, then place the buys with the cash freed."
    else:
        steps_note = f"Not a rebalance day: nothing to do. Next rebalance {reb_txt}. Just let the winners run."
    steps = f'<div class="banner ok">{steps_note}</div>'

    cards = []
    for i, r in B.iterrows():
        fid = f"b{i}"
        figs[fid] = chart(ctx["P"], ctx["S"], r.Ticker)
        cards.append(f"""<div class="card" style="--sc:{sc(r.Sector)}" data-sector="{slug(r.Sector)}" data-search="{esc(r.Ticker + ' ' + r.Sector).lower()}">
<div class="top"></div><div class="body"><div class="row1"><div class="tick">{esc(r.Ticker.replace('.NS', ''))}</div>
<div class="px" style="white-space:nowrap">Buy ≤ <b>₹{fmt(r.Limit)}</b></div></div>
<div class="row1" style="align-items:center">{sector_badge(r.Sector)}<span class="px" style="white-space:nowrap">Qty <b>{r.Qty}</b> · ₹{r.Amount:,.0f}</span></div>
<div class="tags"><span class="tag" style="--tc:#7c3aed">🏆 Rank {r.Rank}</span>
<span class="tag" style="--tc:#15803d">6M {r['Ret6M%']:+.0f}%</span><span class="tag" style="--tc:#0e7490">12M {r['Ret12M%']:+.0f}%</span>
<span class="tag" style="--tc:#d97706">{r['FromHigh%']:+.0f}% from high</span></div>
<p class="muted" style="margin:0;font-size:12px">Hold while it stays in the top {int(p.buffer * p.n)}, above its 200-day average and
within 25% of its 52-week high. Checked every {p.rebalance} trading days. No fixed target.</p>
<div class="foot"><span>Volatility {r['Vol%']:.0f}%/yr</span><button class="btn" data-chart="{fid}" data-title="{esc(r.Ticker)}">📈 Chart</button></div>
</div></div>""")
    hcols = ["Ticker", "Sector", "Action", "Why", "Rank", "Qty", "BuyDate", "BuyPrice", "Close", "PnL", "PnLPct"]
    hold_html = (table(H[hcols].round(2), hcols, sector_col="Sector", pill_col="Action", signed=("PnL", "PnLPct"))
                 if len(H) else '<div class="banner">holdings.csv is empty.</div>')
    top = T.head(int(p.buffer * p.n) + 15).reset_index(names="Ticker")
    top["In portfolio"] = top.Ticker.isin(set(H.Ticker) if len(H) else set())
    tcols = ["Ticker", "Sector", "Rank", "Score", "Close", "Ret6M%", "Ret12M%", "Vol%", "FromHigh%", "AboveSMA200%",
             "TurnoverCr", "Eligible", "In portfolio"]
    counts = top[top.Rank.notna() & (top.Rank <= p.buffer * p.n)].Sector.value_counts()
    sec_tiles = "".join(f'<span class="tag" style="--tc:{sc(s)}">{icon(s)} {esc(s)} · {n}</span>' for s, n in counts.items())
    body = f"""<div class="kpis">{k}</div>{banner}{steps}
<section><h2>📌 Your holdings</h2>{hold_html}</section>
<section data-sector-section><h2>🟢 Buy at tomorrow's open <small>equal money per stock (₹{a.capital / p.n:,.0f}) ·
limit = today's close + 1% · skip if it opens higher</small></h2>
{'<div class="grid">' + ''.join(cards) + '</div>' if cards else '<div class="banner">No buys today.</div>'}</section>
<section><h2>🔥 Where the momentum is <small>sectors among the top {int(p.buffer * p.n)} ranks</small></h2><div class="tags">{sec_tiles}</div></section>
{chips([(s, int(n)) for s, n in top.Sector.value_counts().items()], "Search ticker or sector…")}
<section data-sector-section><h2>🏆 Momentum ranking today <small>top {len(top)}; holdings are kept while ranked ≤ {int(p.buffer * p.n)}</small></h2>
{table(top[tcols].round(2), tcols, sector_col="Sector", fade=lambda r: not r.Eligible, signed=("Ret6M%", "Ret12M%", "FromHigh%", "AboveSMA200%"))}</section>
<section><h2>How it works</h2><p class="muted">Score = average of the cross-sectional z-scores of 6-month and 12-month return,
each divided by 1-year volatility (steady risers beat jumpy ones). Eligible = above 200-day average, within 25% of the 52-week high,
≥ ₹10 cr daily turnover. Hold {p.n} stocks, max {p.max_sector} per sector. Rebalance every {p.rebalance} trading days.
New buys only while NIFTY is above its 200-day average. Backtest since {sm.get('since', '2018')}: {sm.get('cagr', '–')}% a year
(range {sm.get('cagr_range', ['–', '–'])[0]}–{sm.get('cagr_range', ['–', '–'])[1]}% depending on start day), worst drop {sm.get('maxdd', '–')}%;
optimistic because the stock list is today's.</p></section>"""
    sub = (f"Data up to {day:%d %b %Y} · capital ₹{a.capital:,.0f} · {p.n} stocks · generated {datetime.now(IST):%d %b %Y %H:%M} IST")
    return page(f"Momentum rotation · {day:%d %b %Y}", "Daily report", sub, body, figs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capital", type=float, default=1_000_000, help="total money for this system (cash + holdings)")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    p = M.Params()
    print("[1/3] Prices…")
    P, nifty = M.load()
    if market_open_now():
        today = datetime.now(IST).date()
        P = {k: v[v.index.date < today] for k, v in P.items()}
        nifty = nifty[nifty.index.date < today]
    S = M.signals(P, nifty)
    day = P["close"].index[-1]
    reb = M.is_rebalance(P["close"].index, day, p.rebalance)
    nxt = M.next_rebalance(P["close"].index, p.rebalance) or p.rebalance
    regime_ok = bool(S["regime_ok"].iloc[-1])
    print("[2/3] Ranking and checking holdings…")
    T = table_today(P, S, day)
    hold = read_holdings()
    H, B = plan(T, hold, p, a.capital, reb, regime_ok)
    print("[3/3] Report…")
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    ctx = dict(a=a, p=p, T=T, H=H, B=B, P=P, S=S, day=day, reb=reb, next=nxt, regime_ok=regime_ok,
               nifty=float(nifty.Close.iloc[-1]), nifty200=float(nifty.Close.rolling(200).mean().iloc[-1]),
               summary=json.loads(SUMMARY.read_text()) if SUMMARY.exists() else {})
    html = out / f"momentum_daily_{day.date()}.html"
    html.write_text(build_html(ctx), encoding="utf-8")
    orders = []
    if len(H):
        orders += [dict(Action="SELL", Ticker=r.Ticker, Qty=r.Qty, Price="market at open", Why=r.Why)
                   for _, r in H[H.Action == "SELL"].iterrows()]
    orders += [dict(Action="BUY", Ticker=r.Ticker, Qty=r.Qty, Price=f"limit {r.Limit}", Why=f"rank {r.Rank}")
               for _, r in B.iterrows()]
    if orders:
        pd.DataFrame(orders).to_csv(out / f"orders_{day.date()}.csv", index=False)
    print(f"\nData up to {day.date()} · NIFTY trend {'UP' if regime_ok else 'DOWN (no new buys)'} · "
          f"rebalance {'TODAY' if reb else f'in {nxt} trading days'}")
    if len(H):
        print("\nHOLDINGS\n" + H[["Ticker", "Action", "Why", "PnLPct"]].round(1).to_string(index=False))
    if len(B):
        print("\nBUY AT TOMORROW'S OPEN\n" + B[["Ticker", "Sector", "Rank", "Limit", "Qty", "Amount"]].to_string(index=False))
    print(f"\n→ {html}")
    if not a.no_open:
        webbrowser.open(html.resolve().as_uri())


if __name__ == "__main__":
    main()
