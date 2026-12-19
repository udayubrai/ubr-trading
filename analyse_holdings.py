"""Check a Zerodha Kite holdings export (Console → Portfolio → Holdings → Download .xlsx) against the
Quality Accumulator rules.

  python analyse_holdings.py "C:\\path\\holdings-XXXX.xlsx"

For every holding: trend, long-run score and rank against the NIFTY 500, liquidity, basic fundamentals, and what the
rules say (keep and add on dips / keep / exit at the next review). Writes reports/holdings_<date>.html (not committed).
Educational tool, not investment advice.
"""
import argparse
import webbrowser
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import accumulate as A
from data import get_hourly, get_prices
from invest import IST, fundamentals_ok, stock_chart

ROOT = Path(__file__).parent
BSE_ONLY = {"ALSTONE": "ALSTONE.BO", "SHIVACEM": "SHIVACEM.BO", "SIKA": "SIKA.BO"}   # thin/absent on Yahoo's NSE feed


def read_kite(path) -> pd.DataFrame:
    raw = pd.read_excel(path, sheet_name="Equity", header=None)
    hdr = raw.index[raw.apply(lambda r: r.astype(str).str.strip().eq("Symbol").any(), axis=1)][0]
    d = pd.read_excel(path, sheet_name="Equity", header=hdr)
    d = d.loc[:, ~d.columns.astype(str).str.startswith("Unnamed")]
    d = d[d.Symbol.notna() & (d.Symbol.astype(str).str.strip() != "")]
    d = d.rename(columns={"Quantity Available": "Qty", "Quantity Long Term": "QtyLT", "Average Price": "Avg",
                          "Previous Closing Price": "LTP", "Sector": "KiteSector"})
    d["Base"] = d.Symbol.astype(str).str.replace(r"-(XT|BE|BZ|SM|ST|T|Z)$", "", regex=True)
    d["Qty"] = d.Qty.astype(float)
    d["Invested"] = d.Qty * d.Avg
    d["Value"] = d.Qty * d.LTP
    d["PnL"] = d.Value - d.Invested
    d["PnLPct"] = (d.LTP / d.Avg - 1) * 100
    return d[["Symbol", "Base", "KiteSector", "Qty", "QtyLT", "Avg", "LTP", "Invested", "Value", "PnL", "PnLPct"]]


def load_with(holdings: pd.DataFrame):
    P, nifty = A.load()
    want = {b: BSE_ONLY.get(b, f"{b}.NS") for b in holdings.Base}
    extra = [t for t in want.values() if t not in P["close"].columns]
    if extra:
        px = get_prices(extra, period="10y")
        bad = [t for t in extra if t not in px or len(px[t]) < 250]
        for t in bad:                                 # fall back to BSE
            alt = t.replace(".NS", ".BO")
            if alt != t:
                px.update(get_prices([alt], period="10y"))
                if alt in px:
                    want = {b: (alt if v == t else v) for b, v in want.items()}
        idx = P["close"].index
        for t in set(want.values()):
            if t in px and t not in P["close"].columns:
                df = px[t].reindex(idx)
                for k, col in [("open", "Open"), ("high", "High"), ("low", "Low"), ("close", "Close"), ("volume", "Volume")]:
                    P[k][t] = df[col].ffill(limit=5) if k == "close" else df[col]
    return P, nifty, want


def verdict(r, watch):
    flags = []
    if r.Turnover < 1 or r.LTP < 20:
        flags.append("penny / illiquid")
    if not r.FundOK:
        flags.append(f"weak fundamentals ({r.FundNote})")
    if r.LTP > A.MAX_PRICE:
        flags.append(f"share above ₹{A.MAX_PRICE:,.0f}: no adds")
    if not np.isfinite(r.Rank):
        why = "not scored (" + ("under 3 years of history" if not np.isfinite(r.CAGR3y) else "trades under ₹5 cr a day") + ")"
        rule = "EXIT AT REVIEW" if r.AboveSMA200 < 0 else "KEEP, NO ADDS"
        return rule, why, flags
    if r.Rank <= watch:
        return "KEEP + ADD ON DIPS", f"rank {r.Rank:.0f}: on the top-{watch} watchlist", flags
    if r.Rank <= 2 * watch or r.AboveSMA200 >= 0:
        return "KEEP", f"rank {r.Rank:.0f}" + ("" if r.AboveSMA200 >= 0 else ", below its 200-day average"), flags
    return "EXIT AT REVIEW", f"rank {r.Rank:.0f} (outside top {2 * watch}) and {r.AboveSMA200:.0f}% below its 200-day average", flags


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xlsx")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    H = read_kite(a.xlsx)
    print(f"[1/3] {len(H)} holdings; prices…")
    P, nifty, want = load_with(H)
    S = A.compounder(P, max_price=1e12)                # score every holding, whatever its price
    c = P["close"]
    i = len(c.index) - 1
    H["Ticker"] = H.Base.map(want)
    tick = [t for t in H.Ticker if t in c.columns]
    print("[2/3] Fundamentals…")
    F = fundamentals_ok(tick)
    rows = []
    for _, r in H.iterrows():
        t = r.Ticker
        has = t in c.columns and c[t].notna().sum() > 30
        g = (lambda k: S[k][t].iloc[i] if has else np.nan)
        row = dict(r)
        row.update(Name=A.NAME_OF.get(t, r.Base), Cap=A.CAP_OF.get(t, "Micro/other"), Sector=A.SECTOR_OF.get(t, ""),
                   Rank=g("rank"), CAGR3y=g("cagr3") * 100, Ret1y=g("r12") * 100, FromHigh=g("dd") * 100,
                   AboveSMA200=(c[t].iloc[i] / S["sma200"][t].iloc[i] - 1) * 100 if has else np.nan,
                   RSI=g("rsi"), Turnover=g("turnover"),
                   ROE=F.ROE.get(t, np.nan), PE=F.PE.get(t, np.nan), EPSGrowth=F.EPSGrowth.get(t, np.nan),
                   FundOK=bool(F.FundOK.get(t, True)), FundNote=F.FundNote.get(t, ""))
        rows.append(row)
    D = pd.DataFrame(rows)
    D[["Rule", "Why", "Flags"]] = D.apply(lambda r: pd.Series(verdict(r, A.AParams().watch)), axis=1)
    D["Flags"] = D.Flags.map(lambda f: "; ".join(f))
    D["Weight"] = D.Value / D.Value.sum() * 100
    D["LTshare"] = (D.QtyLT / D.Qty).clip(0, 1)
    D = D.sort_values(["Rule", "Value"], ascending=[True, False])
    print("[3/3] Report…")
    out = ROOT / "reports" / f"holdings_{datetime.now(IST):%Y-%m-%d}.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(build_html(D, P, S), encoding="utf-8")
    cols = ["Base", "Qty", "Avg", "LTP", "PnLPct", "Weight", "Rank", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200", "RSI", "Turnover", "ROE", "Rule", "Flags"]
    with pd.option_context("display.width", 250, "display.max_colwidth", 40):
        print(D[cols].round(1).to_string(index=False))
    print(f"Report: {out}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())
    return D


def build_html(D, P, S) -> str:
    from theme import esc, page, slug, table

    def kpi(lab, v, sub, col):
        return f'<div class="kpi" style="--kc:{col}"><span>{lab}</span><b>{v}</b><small>{sub}</small></div>'
    figs = {}
    HR = get_hourly([t for t in D.Ticker if t in P["close"].columns])
    empty = pd.DataFrame(columns=["Date", "Ticker", "Action", "Qty", "Price"])

    def btn(t):
        if t not in P["close"].columns:
            return ""
        fid = f"c_{slug(t)}"
        figs[fid] = stock_chart(P, S, t, empty, A.AParams(), HR)
        return f'<button class="btn" data-chart="{fid}" data-title="{esc(t)}">📈</button>'
    D = D.assign(Chart=D.Ticker.map(btn))
    inv, val = D.Invested.sum(), D.Value.sum()
    g = D.groupby("Rule").agg(n=("Base", "size"), value=("Value", "sum"), pnl=("PnL", "sum"))
    k = "".join([kpi("Invested", f"₹{inv:,.0f}", f"{len(D)} stocks", "#64748b"),
                 kpi("Worth now", f"₹{val:,.0f}", f"P&L ₹{val - inv:+,.0f} ({(val / inv - 1) * 100:+.1f}%)", "#15803d" if val >= inv else "#b91c1c"),
                 kpi("Winners / losers", f"{(D.PnL > 0).sum()} / {(D.PnL < 0).sum()}", f"gains ₹{D.PnL[D.PnL > 0].sum():,.0f} · losses ₹{D.PnL[D.PnL < 0].sum():,.0f}", "#7c3aed"),
                 *[kpi(r, f"{int(g.loc[r, 'n'])}", f"₹{g.loc[r, 'value']:,.0f} · {g.loc[r, 'value'] / val * 100:.0f}% of portfolio",
                       {"KEEP + ADD ON DIPS": "#15803d", "KEEP": "#0e7490", "KEEP, NO ADDS": "#d97706", "EXIT AT REVIEW": "#b91c1c"}[r])
                   for r in ["KEEP + ADD ON DIPS", "KEEP", "KEEP, NO ADDS", "EXIT AT REVIEW"] if r in g.index]])
    cols = ["Chart", "Base", "Name", "Cap", "Rule", "Why", "Flags", "Qty", "Avg", "LTP", "Invested", "Value", "PnL", "PnLPct",
            "Weight", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200", "RSI", "Turnover", "ROE", "PE"]
    T = D[cols].copy()
    T["Rule"] = T.Rule.map(lambda x: "SELL: " + x if x.startswith("EXIT") else "HOLD: " + x)
    sec = D.groupby("KiteSector").Value.sum().sort_values(ascending=False)
    sec_html = "".join(f'<span class="tag" style="--tc:#0e7490">{esc(s)} · {v / val * 100:.0f}%</span>' for s, v in sec.items())
    body = f"""<div class="kpis">{k}</div>
<div class="banner">This checks each holding against the Quality Accumulator rules. It is a rules-based screen, not personal
investment advice: decisions, timing and tax are yours (consider a SEBI-registered adviser for personal advice).</div>
<section><h2>Every holding vs the rules</h2>
{table(T.round(1), cols, pill_col="Rule", signed=("PnL", "PnLPct", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200"), nd=1, raw=("Chart",))}
<p class="muted">Rules: KEEP + ADD = in today's top-20 watchlist. KEEP = in the top 40, or above its 200-day average.
EXIT AT REVIEW = outside the top 40 <b>and</b> below its 200-day average (the accumulator's only sell rule).
Not scored = under 3 years of history or under ₹5 cr traded a day. Turnover in ₹ cr/day.</p></section>
<section><h2>Sector spread (Kite's sectors)</h2><div class="tags">{sec_html}</div></section>"""
    return page("Your Kite holdings vs the rules", "Holdings check", f"generated {datetime.now(IST):%d %b %Y %H:%M} IST", body, figs)


if __name__ == "__main__":
    main()
