"""UBR Quality Accumulator: daily report, backtest and your own trade log (run after 15:30 IST, ~1 minute).

  python invest.py                                  report: what to buy / add / sell, your portfolio, the backtest
  python invest.py --unit 5000                      rupees per buy unit (default ₹5,000; the stock's qty is unit ÷ price)
  python invest.py buy LAURUSLABS 2 2731.5          record a buy you made (optional --date 2026-12-21)
  python invest.py sell LAURUSLABS 2 2950           record a sale

Your trades live in my_trades.csv (Date, Ticker, Action, Qty, Price). It is never committed.
"""
import argparse
import json
import webbrowser
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import accumulate as A
from accumulate import CAP_OF, NAME_OF, SECTOR_OF
from momentum import buy_cost, next_rebalance, sell_cost
from universe import to_ticker

ROOT = Path(__file__).parent
TRADES = ROOT / "my_trades.csv"
REPORTS = ROOT / "reports"
IST = timezone(timedelta(hours=5, minutes=30))
P_DEFAULT = A.AParams()


# ------------------------------------------------------------------------------ your trades
def read_trades() -> pd.DataFrame:
    if not TRADES.exists():
        pd.DataFrame(columns=["Date", "Ticker", "Action", "Qty", "Price"]).to_csv(TRADES, index=False)
    t = pd.read_csv(TRADES, parse_dates=["Date"])
    t["Ticker"] = t.Ticker.astype(str).map(lambda s: s if s.endswith(".NS") or s.endswith(".BO") else to_ticker(s))
    return t


def positions(t: pd.DataFrame) -> pd.DataFrame:
    """Average-cost holdings from the trade log."""
    rows = []
    for tk, g in t.sort_values("Date").groupby("Ticker"):
        q, cost, realised, charges, last_buy = 0, 0.0, 0.0, 0.0, None
        for _, r in g.iterrows():
            v = r.Qty * r.Price
            if r.Action.upper() == "BUY":
                ch = buy_cost(v)
                q += r.Qty; cost += v + ch; charges += ch; last_buy = r.Date
            else:
                ch = sell_cost(v)
                avg = cost / q if q else 0
                realised += v - ch - avg * r.Qty
                cost -= avg * r.Qty; q -= r.Qty; charges += ch
        rows.append(dict(Ticker=tk, Qty=int(q), Invested=cost, Realised=realised, Charges=charges, LastBuy=last_buy))
    return pd.DataFrame(rows).set_index("Ticker") if rows else pd.DataFrame(
        columns=["Qty", "Invested", "Realised", "Charges", "LastBuy"])


def record(action, ticker, qty, price, when):
    t = read_trades()
    tk = to_ticker(ticker.upper().replace(".NS", ""))
    if action == "sell":
        held = positions(t)
        have = int(held.Qty.get(tk, 0)) if len(held) else 0
        if qty > have:
            raise SystemExit(f"You hold {have} {tk}; cannot sell {qty}.")
    row = dict(Date=pd.Timestamp(when or date.today()), Ticker=tk, Action=action.upper(), Qty=int(qty), Price=float(price))
    pd.concat([t, pd.DataFrame([row])], ignore_index=True).to_csv(TRADES, index=False, date_format="%Y-%m-%d")
    print(f"Recorded {action.upper()} {qty} {tk} @ ₹{price:,.2f}")
    pos = positions(read_trades())
    pos = pos[pos.Qty > 0]
    print(f"Holding {len(pos)} stocks: {', '.join(pos.index.str.replace('.NS', '')) or '—'}")


# ------------------------------------------------------------------------------- today's plan
def fundamentals_ok(tickers) -> pd.DataFrame:
    """Basic sanity check on today's fundamentals (not backtestable). Missing data passes."""
    try:
        from data import get_fundamentals
        F = get_fundamentals(list(tickers))
    except Exception:
        return pd.DataFrame(index=list(tickers), data={"FundOK": True, "FundNote": "fundamentals unavailable"})
    out = []
    for t in tickers:
        r = F.loc[t] if t in F.index else pd.Series(dtype=object)
        num = lambda k: float(r[k]) if k in r and r[k] is not None and pd.notna(r[k]) else np.nan
        roe, de, eps, pe = num("ROE"), num("DebtEq"), num("EPSGrowth"), num("PE")
        fin = SECTOR_OF.get(t, "").startswith("Banking")
        bad = []
        if np.isfinite(roe) and roe < 0.10: bad.append(f"ROE {roe * 100:.0f}%")
        if not fin and np.isfinite(de) and de > 150: bad.append(f"debt/equity {de / 100:.1f}")
        if np.isfinite(eps) and eps < -0.25: bad.append(f"earnings {eps * 100:+.0f}%")
        out.append(dict(Ticker=t, ROE=round(roe * 100, 1) if np.isfinite(roe) else np.nan,
                        PE=round(pe, 1) if np.isfinite(pe) else np.nan,
                        EPSGrowth=round(eps * 100, 1) if np.isfinite(eps) else np.nan,
                        FundOK=not bad, FundNote="; ".join(bad)))
    return pd.DataFrame(out).set_index("Ticker")


def plan(P, S, p: A.AParams, unit: float, trades: pd.DataFrame):
    c = P["close"]
    i = len(c.index) - 1
    day = c.index[i]
    rank, dd, hi, sma = S["rank"].iloc[i], S["dd"].iloc[i], S["hi252"].iloc[i], S["sma200"].iloc[i]
    pos = positions(trades)
    held = pos[pos.Qty > 0] if len(pos) else pos
    watch = list(rank[rank <= p.watch].sort_values().index)
    picks = [t for t in A.MY.Ticker if t in c.columns and c[t].notna().any()]
    missing = [t for t in A.MY.Ticker if t not in picks]
    F = fundamentals_ok(set(watch) | set(held.index) | set(picks))
    review_in = next_rebalance(c.index, p.reselect)
    rows = []

    def why_not(t, px, fok):
        if t in A.SME:
            return "SME board: trades only in fixed lots (often ₹1 lakh+ per lot), so it can't be bought in small units; not scored"
        if p.skip_n200 and t in A.N200:
            return "NIFTY 200 stock: your rule is mid & small caps only"
        if px > p.max_price:
            return f"share price ₹{px:,.0f} is above your ₹{p.max_price:,.0f} limit"
        if not np.isfinite(S["cagr3"][t].iloc[i]):
            return f"only {c[t].notna().sum() / 21:.0f} months of price history; needs 3 years to score"
        if not S["turnover"][t].iloc[i] >= A.MIN_TURNOVER_CR:
            return f"trades only ₹{S['turnover'][t].iloc[i]:.1f} cr a day (needs ≥ ₹{A.MIN_TURNOVER_CR:.0f} cr)"
        if not fok:
            return f"fundamentals: {F.FundNote.get(t, '')}"
        rk = rank.get(t, np.nan)
        return (f"rank {rk:.0f} of {int(rank.count())}: needs the top {p.watch}. Not a buy yet; it becomes one if it climbs in"
                if np.isfinite(rk) else "not ranked today")
    for t in dict.fromkeys(watch + list(held.index) + picks):
        px, x = c[t].iloc[i], dd[t]
        if not np.isfinite(px):
            continue
        h = held.loc[t] if t in held.index else None
        # ladder levels already bought: your buys since the stock was last within 5% of its 52-week high
        near = S["dd"][t].iloc[:i + 1] > -A.REARM
        rearm = near[near].index.max() if near.any() else c.index[0]
        buys = trades[(trades.Ticker == t) & (trades.Action.str.upper() == "BUY") & (trades.Date > rearm)]
        reached = int(sum(x <= -L for L in p.levels)) if np.isfinite(x) else 0
        on_watch = t in watch
        fok = bool(F.FundOK.get(t, True))
        units, action, why = 0, "HOLD", ""
        if h is None:
            if on_watch and fok:
                units = 1 + sum(p.units[:reached])
                action = "BUY"
                why = "starter" + (f" + {sum(p.units[:reached])} dip unit(s): {-x * 100:.0f}% below its 52-week high" if reached else "")
            elif on_watch:
                action, why = "SKIP", f"fundamentals: {F.FundNote.get(t, '')}"
            else:
                action, why = "WATCH", why_not(t, px, fok)
        else:
            weak = not (np.isfinite(rank.get(t, np.nan)) and rank[t] <= 2 * p.watch)
            broken = weak and np.isfinite(sma[t]) and px < sma[t]
            done = min(len(buys), len(p.levels))
            if broken:
                action = "SELL" if review_in == 0 else "⚠ SELL AT REVIEW"
                why = (f"out of the top {2 * p.watch} and below its 200-day average"
                       + ("" if review_in == 0 else f"; quarterly review in {review_in} trading days unless it recovers"))
            elif on_watch and fok and reached > done:
                units = sum(p.units[done:reached])
                action, why = "ADD", f"dip: {-x * 100:.0f}% below its 52-week high (level {reached} of {len(p.levels)})"
            elif not on_watch:
                why = "kept, but off the watchlist: no new adds"
            else:
                nxt = next((L for L in p.levels if x > -L), None)
                why = f"next add below ₹{hi[t] * (1 - nxt):,.0f} ({-nxt * 100:.0f}% from high)" if nxt else "all dip levels bought"
        limit = round(px * 1.01, 2)
        if units and px > p.max_price:
            units, action, why = 0, "HOLD", f"share price ₹{px:,.0f} is above your ₹{p.max_price:,.0f} limit: no adds"
        qty = int(units * max(1, unit // limit)) if units else 0
        note = ""
        rows.append(dict(Ticker=t, Name=NAME_OF.get(t, t), Cap=CAP_OF.get(t, ""), Sector=SECTOR_OF.get(t, ""), Action=action, Why=why, Units=units, Qty=qty, Limit=limit,
                         Close=round(px, 2), Rank=rank.get(t, np.nan), FromHigh=round(x * 100, 1) if np.isfinite(x) else np.nan,
                         CAGR3y=round(S["cagr3"][t].iloc[i] * 100, 1), Ret1y=round(S["r12"][t].iloc[i] * 100, 1),
                         AboveSMA200=round((px / sma[t] - 1) * 100, 1) if np.isfinite(sma[t]) else np.nan,
                         Add1=round(hi[t] * (1 - p.levels[0]), 2), Add2=round(hi[t] * (1 - p.levels[1]), 2),
                         Add3=round(hi[t] * (1 - p.levels[2]), 2), Note=note,
                         HeldQty=int(h.Qty) if h is not None else 0,
                         Invested=round(h.Invested, 2) if h is not None else 0.0,
                         Value=round(h.Qty * px, 2) if h is not None else 0.0,
                         ROE=F.ROE.get(t, np.nan) if "ROE" in F else np.nan, PE=F.PE.get(t, np.nan) if "PE" in F else np.nan,
                         FundOK=fok, RSI=round(S['rsi'][t].iloc[i], 1), MyPick=t in set(A.MY.Ticker)))
    T = pd.DataFrame(rows)
    T["PnL"] = (T.Value - T.Invested).where(T.HeldQty > 0)
    T["PnLPct"] = (T.PnL / T.Invested * 100).where(T.HeldQty > 0).round(1)
    T.attrs['missing'] = missing
    return day, T, review_in, pos


# ----------------------------------------------------------------------------------- backtest
def backtests(P, nifty, S, p: A.AParams):
    idx = P["close"].index
    last = idx[-1]
    windows = {"Since Jan 2020": pd.Timestamp("2020-01-01"), "Last 5 years": last - pd.DateOffset(years=5),
               "Last 3 years": last - pd.DateOffset(years=3), "Last 12 months": last - pd.DateOffset(years=1)}
    rows, runs = [], {}
    for name, s in windows.items():
        for lab, q in [("Dip ladder (your rules)", p), ("Same stocks, 1 unit every month", A.AParams(**{**p.__dict__, "mode": "monthly"})),
                       ("Dip ladder, fixed 1 share", A.AParams(**{**p.__dict__, "rupees": 0, "qty": 1}))]:
            L, O, m = A.run(P, nifty, S, q, s)
            if lab.startswith("Dip ladder (your"):
                runs[name] = (L, O, m)
            rows.append({"Period": name, "Method": lab, "Put in ₹": round(m["invested"]), "Got back ₹": round(m["realised_cash"]),
                         "Worth now ₹": round(m["market_value"]), "Profit ₹": round(m["pnl"]),
                         "Profit %": round(m["pnl"] / m["invested"] * 100, 1) if m["invested"] else np.nan,
                         "XIRR %": round(m["xirr"] * 100, 1),
                         "NIFTY profit %": round(m["nifty_pnl"] / m["invested"] * 100, 1) if m["invested"] else np.nan,
                         "NIFTY XIRR %": round(m["nifty_xirr"] * 100, 1), "Buys": m["buys"], "Sells": m["sells"]})
    roll = []
    for s in pd.date_range("2020-01-01", last - pd.DateOffset(years=1), freq="QS"):
        _, _, m = A.run(P, nifty, S, p, s, s + pd.DateOffset(years=1))
        roll.append({"Start": f"{s:%b %Y}", "Put in ₹": round(m["invested"]), "Profit %": round(m["pnl"] / m["invested"] * 100, 1),
                     "NIFTY same days %": round(m["nifty_pnl"] / m["invested"] * 100, 1)})
    R = pd.DataFrame(roll)
    R["Beat NIFTY"] = R["Profit %"] > R["NIFTY same days %"]
    return pd.DataFrame(rows), runs, R


# --------------------------------------------------------------------------------------- HTML
def stock_chart(P, S, t, trades, p: A.AParams = P_DEFAULT, hourly=None):
    """Data for the TradingView-style chart. The page computes SMA 200, 52-week high, add levels and RSI 14 itself
    for whichever timeframe you pick (1h, 4h from hourly bars; 1D, 1W, 1M from daily bars)."""
    o, h, l, c, v = (P[k][t].tail(1260) for k in ("open", "high", "low", "close", "volume"))
    ok = c.notna() & o.notna() & h.notna() & l.notna()
    r2 = lambda x: round(float(x), 2)
    d = [[i.strftime("%Y-%m-%d"), r2(a), r2(b), r2(x), r2(y), int(z) if np.isfinite(z) else 0]
         for i, a, b, x, y, z in zip(c.index[ok], o[ok], h[ok], l[ok], c[ok], v[ok])]
    hr = []
    if hourly is not None and t in hourly:
        H = hourly[t]
        for ts, r in H.iterrows():
            ts = pd.Timestamp(ts)
            ts = ts.tz_convert("Asia/Kolkata") if ts.tzinfo else ts
            epoch = int((ts.replace(tzinfo=None) - pd.Timestamp("1970-01-01")).total_seconds())   # IST wall time, shown as-is
            hr.append([epoch, r2(r.Open), r2(r.High), r2(r.Low), r2(r.Close), int(r.Volume) if np.isfinite(r.Volume) else 0])
    mk = [dict(date=r.Date.strftime("%Y-%m-%d"), buy=r.Action.upper() == "BUY", qty=int(r.Qty), price=f"{r.Price:,.0f}")
          for _, r in trades[trades.Ticker == t].sort_values("Date").iterrows()]
    return dict(tv=2, symbol=t.split(".")[0], name=NAME_OF.get(t, t), exch="BSE" if t.endswith(".BO") else "NSE",
                d=d, h=hr, levels=list(p.levels), markers=mk)


def growth_chart(hist):
    import plotly.graph_objects as go
    f = go.Figure()
    f.add_scatter(x=hist.index, y=hist.Invested, name="Money put in", line=dict(color="#64748b", dash="dot"))
    f.add_scatter(x=hist.index, y=hist.Value, name="Worth (holdings + cash received)", line=dict(color="#15803d", width=2.5))
    f.add_scatter(x=hist.index, y=hist.Nifty, name="Same money into NIFTY", line=dict(color="#94a3b8"))
    f.update_layout(height=380, margin=dict(l=60, r=10, t=10, b=30), template="plotly_white", hovermode="x unified",
                    legend=dict(orientation="h", y=1.1), yaxis_title="₹")
    return json.loads(f.to_json())


def build_html(day, T, review_in, pos, BT, runs, R, P, S, trades, p, unit) -> str:
    from theme import chips, esc, fmt, page, sc, sector_badge, slug, table

    def kpi(lab, v, sub, col):
        return f'<div class="kpi" style="--kc:{col}"><span>{lab}</span><b>{v}</b><small>{sub}</small></div>'
    figs = {}
    from data import get_hourly
    HR = get_hourly(list(T.Ticker))
    buys = T[T.Action.isin(["BUY", "ADD"])]
    sells = T[T.Action.str.contains("SELL")]
    mine = T[T.HeldQty > 0]
    inv, val = mine.Invested.sum(), mine.Value.sum()
    realised = pos.Realised.sum() if len(pos) else 0.0
    y1 = BT[(BT.Period == "Last 12 months") & BT.Method.str.startswith("Dip ladder (your")].iloc[0]
    y7 = BT[(BT.Period == "Since Jan 2020") & BT.Method.str.startswith("Dip ladder (your")].iloc[0]
    k = "".join([
        kpi("Buy / add tomorrow", f"{len(buys)}", f"≈ ₹{(buys.Qty * buys.Limit).sum():,.0f}" if len(buys) else "nothing today", "#15803d"),
        kpi("Sell", f"{len(sells)}", "at a quarterly review" if len(sells) else "none", "#b91c1c"),
        kpi("Your portfolio", f"₹{val:,.0f}" if len(mine) else "empty", f"put in ₹{inv:,.0f} · P&L ₹{val - inv:+,.0f}" if len(mine) else "record buys with invest.py buy", "#7c3aed"),
        kpi("Next quarterly review", "today" if review_in == 0 else f"in {review_in}d", "watchlist refresh + sell check", "#d97706"),
        kpi("Backtest since 2020", f"{y7['XIRR %']:.0f}% / yr", f"NIFTY same days {y7['NIFTY XIRR %']:.0f}% · last 12m {y1['Profit %']:+.1f}%", "#1d4ed8")])
    cards = []
    for n, r in buys.sort_values(["Action", "Rank"]).reset_index(drop=True).iterrows():
        fid = f"c_{slug(r.Ticker)}"
        if fid not in figs:
            figs[fid] = stock_chart(P, S, r.Ticker, trades, p, HR)
        qty_txt = f"Qty <b>{r.Qty}</b> · ₹{r.Qty * r.Limit:,.0f}" if r.Qty else "Qty <b>1?</b>"
        cards.append(f"""<div class="card" style="--sc:{sc(r.Sector)}" data-sector="{slug(r.Sector)}" data-search="{esc(r.Ticker + ' ' + r.Sector).lower()}">
<div class="top"></div><div class="body"><div class="row1"><div class="tick" title="{esc(r.Name)}">{esc(r.Ticker.replace('.NS', ''))} <small class="muted" style="font-size:11px">{esc(r.Cap)}</small></div>
<div class="px" style="white-space:nowrap">{r.Action} ≤ <b>₹{fmt(r.Limit)}</b></div></div>
<div class="row1" style="align-items:center">{sector_badge(r.Sector)}<span class="px" style="white-space:nowrap">{qty_txt}</span></div>
<div class="tags"><span class="tag" style="--tc:#7c3aed">🏆 Rank {r.Rank:.0f}</span><span class="tag" style="--tc:#15803d">3y {r.CAGR3y:+.0f}%/yr</span>
<span class="tag" style="--tc:#0e7490">1y {r.Ret1y:+.0f}%</span><span class="tag" style="--tc:#d97706">{r.FromHigh:+.0f}% from high</span></div>
<p class="muted" style="margin:0;font-size:12px">{esc(r.Why)}. {r.Units} unit(s). Adds next at ₹{r.Add1:,.0f} / ₹{r.Add2:,.0f} / ₹{r.Add3:,.0f}
(−10/−20/−30% from the 52-week high).{(' <b>' + esc(r.Note) + '</b>') if r.Note else ''}</p>
<div class="foot"><span>ROE {fmt(r.ROE, 0)}% · PE {fmt(r.PE, 0)}</span><button class="btn" data-chart="{fid}" data-title="{esc(r.Ticker)}">📈 Chart</button></div>
</div></div>""")
    def chart_btn(t):
        fid = f"c_{slug(t)}"
        if fid not in figs:
            figs[fid] = stock_chart(P, S, t, trades, p, HR)
        return f'<button class="btn" data-chart="{fid}" data-title="{esc(t)}">📈</button>'
    T = T.assign(Chart=T.Ticker.map(chart_btn))
    mine = T[T.HeldQty > 0]
    buys = T[T.Action.isin(["BUY", "ADD"])]
    hcols = ["Chart", "Ticker", "Sector", "Action", "Why", "HeldQty", "Invested", "Value", "PnL", "PnLPct", "Close", "FromHigh", "Rank"]
    hold_html = (table(mine[hcols].round(2), hcols, sector_col="Sector", pill_col="Action", signed=("PnL", "PnLPct", "FromHigh"), raw=("Chart",))
                 if len(mine) else '<div class="banner">No holdings recorded yet. After you buy, run <code>.\\trade buy TICKER QTY PRICE</code>.</div>')
    wl = T[T.Rank <= p.watch].sort_values("Rank")
    wcols = ["Chart", "Ticker", "Name", "Cap", "Sector", "Rank", "Action", "Close", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200", "RSI", "Add1", "Add2", "Add3", "ROE", "PE", "HeldQty"]
    pk = T[T.MyPick]
    pcols = ["Chart", "Ticker", "Name", "Cap", "Sector", "Action", "Why", "Close", "RSI", "CAGR3y", "Ret1y", "FromHigh", "AboveSMA200", "Add1", "Add2", "Add3", "ROE", "PE", "Rank"]
    miss = "".join(f"<li><b>{esc(t)}</b>: Yahoo Finance has no usable price history for it (very new listing or SME board), so it cannot be analysed or charted here.</li>" for t in T.attrs.get("missing", []))
    picks_html = (table(pk[pcols].round(1), pcols, sector_col="Sector", pill_col="Action", signed=("CAGR3y", "Ret1y", "FromHigh", "AboveSMA200"), nd=1, raw=("Chart",)) if len(pk) else "")
    picks_html += f'<ul class="muted">{miss}</ul>' if miss else ""
    # backtest pieces
    L1, O1, m1 = runs["Last 12 months"]
    figs["g1"] = growth_chart(m1["hist"])
    figs["g7"] = growth_chart(runs["Since Jan 2020"][2]["hist"])
    charges = (L1.Amount.abs() - L1.Qty * L1.Price).abs().sum() if len(L1) else 0
    bs = pd.DataFrame([("Money put in (all buys, incl. charges)", m1["invested"]), ("Received from sales", m1["realised_cash"]),
                       ("Holdings worth at the last close", m1["market_value"]), ("Profit / loss", m1["pnl"]),
                       ("Charges paid (STT, stamp, DP, slippage)", charges),
                       ("Same buys into NIFTY would be worth", m1["nifty_value"]), ("NIFTY profit / loss", m1["nifty_pnl"])],
                      columns=["Item", "Amount ₹"])
    led = L1.assign(Ticker=L1.Ticker.str.replace(".NS", ""), Date=L1.Date.dt.strftime("%d %b %y")).iloc[::-1] if len(L1) else L1
    O1 = O1.sort_values("PnL", ascending=False) if len(O1) else O1
    body = f"""<div class="kpis">{k}</div>
<div class="banner ok"><b>Routine:</b> after 15:30 open this report. Place the BUY/ADD orders below as limit orders for tomorrow's open
(limit = today's close + 1%; skip if it opens higher), then record each fill with <code>.\\trade buy TICKER QTY PRICE</code>.
One unit = ₹{unit:,.0f}. No stop-losses: dips are when you add, and stocks are sold only when the long-run story breaks.</div>
<section data-sector-section><h2>🟢 Buy / add at tomorrow's open</h2>
{'<div class="grid">' + ''.join(cards) + '</div>' if cards else '<div class="banner">Nothing to buy today. Wait for dips.</div>'}</section>
<section><h2>🔴 Sell</h2>{table(sells[["Ticker", "Sector", "Action", "Why", "HeldQty", "PnL", "PnLPct"]].round(2), ["Ticker", "Sector", "Action", "Why", "HeldQty", "PnL", "PnLPct"], sector_col="Sector", pill_col="Action", signed=("PnL", "PnLPct")) if len(sells) else '<div class="banner">Nothing to sell.</div>'}</section>
<section><h2>🔎 Your stocks <small>from my_stocks.csv: add or remove symbols there</small></h2>
<p class="muted">Checked with the same rules. BUY/ADD only when the rules say so; WATCH explains what is missing.</p>{picks_html}</section>
<section><h2>📌 Your portfolio <small>realised so far ₹{realised:+,.0f}</small></h2>{hold_html}</section>
{chips([(s, int(n)) for s, n in wl.Sector.value_counts().items()], "Search ticker or sector…")}
<section data-sector-section><h2>⭐ Watchlist: the {p.watch} best long-run compounders today <small>refreshed every quarter · add levels in ₹</small></h2>
{table(wl[wcols + ["FundOK"]].round(1), wcols, sector_col="Sector", pill_col="Action", fade=lambda r: not r.FundOK, signed=("CAGR3y", "Ret1y", "FromHigh", "AboveSMA200"), nd=1, raw=("Chart",))}</section>

<section><h2>🧾 Last 12 months, paper traded with these exact rules <small>{m1['start']:%d %b %Y} → {m1['end']:%d %b %Y} · ₹{unit:,.0f} per unit</small></h2>
<div class="ichart" style="height:380px" data-fig="g1"></div>
{table(bs, list(bs.columns), signed=("Amount ₹",), nd=0)}</section>
<section><h2>🟢 Paper holdings at the end</h2>{table(O1.assign(Ticker=O1.Ticker.str.replace('.NS', '')), list(O1.columns), signed=("PnL", "ReturnPct")) if len(O1) else '<p>None.</p>'}</section>
<section><h2>📒 Every paper buy and sell in the last 12 months</h2>{table(led, list(led.columns), signed=("Amount", "PnL")) if len(led) else '<p>None.</p>'}</section>
<section><h2>📈 Since 2020: money put in vs worth</h2><div class="ichart" style="height:380px" data-fig="g7"></div></section>
<section><h2>📊 All periods <small>XIRR = yearly return on money as it went in; NIFTY = the same rupees put into NIFTY on the same days</small></h2>
{table(BT, list(BT.columns), signed=("Profit ₹", "Profit %", "XIRR %", "NIFTY profit %", "NIFTY XIRR %"), nd=1)}
<p class="muted">"Fixed 1 share" shows why units are in rupees: with 1 share each, a ₹1.3 lakh share outweighs a ₹150 share
nearly 1,000 to 1, so the result is decided by a few expensive stocks.</p></section>
<section><h2>🧪 Every 1-year window since 2020 <small>start each quarter, run 12 months</small></h2>
<p class="muted">Positive in {(R['Profit %'] > 0).mean() * 100:.0f}% of windows, beat NIFTY in {R['Beat NIFTY'].mean() * 100:.0f}%.
Average {R['Profit %'].mean():+.1f}% vs NIFTY {R['NIFTY same days %'].mean():+.1f}%. Worst {R['Profit %'].min():+.1f}%.</p>
{table(R, list(R.columns), signed=("Profit %", "NIFTY same days %"), nd=1)}</section>
<section><h2>How it works</h2><p class="muted">Universe = NIFTY 500 (large, mid and small caps), share price ≤ ₹{p.max_price:,.0f}. Watchlist = top {p.watch} by compounder score (3-year CAGR, 12-month return ÷ volatility,
and how consistently the 1-year return stayed positive), ≥ ₹{A.MIN_TURNOVER_CR:.0f} cr daily turnover, refreshed every {p.reselect} trading days.
Buy 1 unit when a stock joins; add 1 unit at −10%, 1 at −20% and 2 at −30% from its 52-week high; the ladder re-arms when it is back within 5%
of its high. Sell only at a quarterly review, and only if the stock fell out of the top {2 * p.watch} and is below its 200-day average.
Live reports also skip stocks with ROE &lt; 10%, debt/equity &gt; 1.5 (non-banks) or earnings down &gt; 25%; that check uses today's
data only, so it is not in the backtest. <b>The stock list is today's (survivorship bias), so backtest numbers are optimistic.</b></p></section>"""
    sub = f"Data up to {day:%d %b %Y} · unit ₹{unit:,.0f} · generated {datetime.now(IST):%d %b %Y %H:%M} IST"
    return page(f"Quality accumulator · {day:%d %b %Y}", "Daily report", sub, body, figs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", choices=["buy", "sell"])
    ap.add_argument("ticker", nargs="?")
    ap.add_argument("qty", nargs="?", type=int)
    ap.add_argument("price", nargs="?", type=float)
    ap.add_argument("--date")
    ap.add_argument("--unit", type=float, default=5000, help="rupees per buy unit")
    ap.add_argument("--watch", type=int, default=P_DEFAULT.watch)
    ap.add_argument("--max-price", type=float, default=A.MAX_PRICE, help="skip stocks whose share price is above this")
    ap.add_argument("--include-n200", action="store_true", help="also rank NIFTY 200 stocks (default: mid & small caps only)")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    if a.cmd:
        if a.ticker is None or a.qty is None or a.price is None:
            raise SystemExit("usage: python invest.py buy|sell TICKER QTY PRICE [--date YYYY-MM-DD]")
        return record(a.cmd, a.ticker, a.qty, a.price, a.date)
    p = A.AParams(watch=a.watch, rupees=a.unit, max_price=a.max_price, skip_n200=not a.include_n200)
    print("[1/3] Prices…")
    P, nifty = A.load()
    now = datetime.now(IST)
    if now.weekday() < 5 and time(9, 15) <= now.time() < time(15, 31) and P["close"].index[-1].date() == now.date():
        P = {k: v.iloc[:-1] for k, v in P.items()}          # use completed candles only
        nifty = nifty.iloc[:-1]
    S = A.compounder(P, p.max_price, p.skip_n200)
    trades = read_trades()
    print("[2/3] Today's plan…")
    day, T, review_in, pos = plan(P, S, p, a.unit, trades)
    print("[3/3] Backtests…")
    BT, runs, R = backtests(P, nifty, S, p)
    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"invest_{day:%Y-%m-%d}.html"
    out.write_text(build_html(day, T, review_in, pos, BT, runs, R, P, S, trades, p, a.unit), encoding="utf-8")
    orders = T[T.Action.isin(["BUY", "ADD"]) | T.Action.str.contains("SELL")][["Ticker", "Action", "Qty", "Limit", "Why"]]
    orders.to_csv(REPORTS / f"invest_orders_{day:%Y-%m-%d}.csv", index=False)
    print(orders.to_string(index=False) if len(orders) else "No orders today.")
    y = BT[BT.Method.str.startswith("Dip ladder (your")].set_index("Period")[["Profit %", "XIRR %", "NIFTY profit %", "NIFTY XIRR %"]]
    print(y.to_string())
    print(f"Report: {out}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
