"""UBR Quality Accumulator: own good long-run compounders, buy small (1-2 shares) and add more on dips.

How a stock gets on the watchlist (price-based, so it can be backtested without look-ahead):
  * compounder score = average of the cross-sectional z-scores of
        3-year CAGR, 12-month return ÷ volatility, and consistency
        (share of the last 3 years in which the trailing 1-year return was positive)
  * NIFTY 500 universe (large, mid and small caps), share price ≤ ₹5,000, ≥ ₹5 crore traded a day; the watchlist is the top `watch` stocks, refreshed every quarter (63 trading days)
  * live reports also drop stocks that fail a basic fundamentals check (ROE, debt, earnings growth); Yahoo keeps
    only ~4 years of statements, so that check cannot be backtested and is applied only to today's list

When to buy (signals at the close, buy at the next open):
  * starter: one unit when a stock first enters the watchlist
  * dip ladder: one more unit each time it closes 10% / 20% / 30% below its 52-week high (2 units at -30%);
    the ladder re-arms after the stock recovers to within 5% of its high

When to sell: never on price alone. Sell everything only when the compounder story breaks: the stock has fallen
out of the top 2 × watch at a quarterly review AND is below its 200-day average. (A "never sell" mode is also
backtested.)

Returns are measured as XIRR on the actual cash flows, and compared with putting the same rupees into NIFTY 50
on the same days, which is the honest benchmark for buy-in-pieces investing.
"""
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from data import get_prices
from momentum import ANCHOR, buy_cost, is_rebalance, sell_cost
from universe import BENCHMARK, my_stocks, nifty200, wide

UNIVERSE = wide()
SECTOR_OF = dict(zip(UNIVERSE.Ticker, UNIVERSE.Sector))
CAP_OF = dict(zip(UNIVERSE.Ticker, UNIVERSE.Cap))
NAME_OF = dict(zip(UNIVERSE.Ticker, UNIVERSE.Name))
MY = my_stocks()
SME = set(MY.Ticker[MY.SME])
MAX_PRICE = 5000.0                 # never buy a stock whose single share costs more than this
N200 = nifty200()
SKIP_N200 = True                   # rule: mid & small caps only, never a NIFTY 200 stock

MIN_TURNOVER_CR = 5.0


def load(period: str = "10y", refresh: bool = False):
    """NIFTY 500 (large + mid + small caps) daily OHLCV aligned to the NIFTY 50 calendar."""
    px = get_prices(list(UNIVERSE.Ticker) + [BENCHMARK], period=period, refresh=refresh)
    nifty = px.pop(BENCHMARK)
    idx = nifty.index
    f = lambda col: pd.DataFrame({t: df[col] for t, df in px.items()}).reindex(idx)
    P = dict(open=f("Open"), high=f("High"), low=f("Low"), close=f("Close").ffill(limit=5), volume=f("Volume"))
    return P, nifty
REARM = 0.05


@dataclass
class AParams:
    watch: int = 20
    qty: int = 1                      # shares per unit (qty mode)
    rupees: float = 0.0               # if > 0: each unit is this many rupees instead of `qty` shares
    levels: tuple = (0.10, 0.20, 0.30)
    units: tuple = (1, 1, 2)
    starter: bool = True
    sell: str = "break"               # "break" | "never"
    max_price: float = MAX_PRICE      # skip any stock whose share price is above this
    skip_n200: bool = SKIP_N200       # leave NIFTY 200 stocks out of the ranking
    mode: str = "ladder"              # "ladder" | "monthly" (buy one unit of every watchlist stock each month)
    reselect: int = 63

    def label(self):
        return f"{self.mode} · watch {self.watch} · sell {self.sell}" + ("" if self.starter else " · no starter")


def rsi(c: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    """Wilder RSI on daily closes (shown on the report and charts; not a buy rule)."""
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn)


def compounder(P: dict, max_price: float = MAX_PRICE, skip_n200: bool = SKIP_N200) -> dict:
    c = P["close"]
    r = c.pct_change(fill_method=None)
    vol = r.rolling(252, min_periods=200).std() * np.sqrt(252)
    cagr3 = (c / c.shift(756)) ** (1 / 3) - 1
    r12 = c / c.shift(252) - 1
    consist = (r12 > 0).astype(float).where(r12.notna()).rolling(504, min_periods=400).mean()

    def z(x):
        return x.sub(x.mean(axis=1), axis=0).div(x.std(axis=1), axis=0)
    keep = (lambda x: x.drop(columns=[t for t in c.columns if t in N200]).reindex(columns=c.columns)) if skip_n200 else (lambda x: x)
    # with skip_n200, mid & small caps are only compared with each other
    score = (z(keep(cagr3)) + z(keep(r12 / vol)) + z(keep(consist))) / 3
    turnover = (c * P["volume"]).rolling(20).mean() / 1e7
    score = score.where((turnover >= MIN_TURNOVER_CR) & (c <= max_price))
    sme = [t for t in SME if t in score.columns]
    if sme:
        score[sme] = np.nan                # SME stocks trade in fixed lots: not buyable in small units
    hi252 = P["high"].rolling(252, min_periods=200).max()
    sma200 = c.rolling(200, min_periods=200).mean()
    return dict(score=score, rank=score.rank(axis=1, ascending=False), rsi=rsi(c), cagr3=cagr3, r12=r12, vol=vol,
                consist=consist, hi252=hi252, sma200=sma200, dd=c / hi252 - 1, turnover=turnover)


def xirr(flows: list[tuple[pd.Timestamp, float]]) -> float:
    if not flows:
        return np.nan
    d0 = flows[0][0]
    t = np.array([(d - d0).days / 365.25 for d, _ in flows])
    v = np.array([f for _, f in flows])
    if not (v < 0).any() or not (v > 0).any():
        return np.nan
    lo, hi = -0.99, 10.0
    f = lambda r: (v / (1 + r) ** t).sum()
    if f(lo) * f(hi) > 0:
        return np.nan
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(lo) * f(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def run(P: dict, nifty: pd.DataFrame, S: dict, p: AParams, start, end=None):
    """Simulate. Returns (lots DataFrame, flows list, nifty_flows list, summary dict)."""
    c, o = P["close"], P["open"]
    idx = c.index
    start = pd.Timestamp(start)
    end = pd.Timestamp(end) if end is not None else idx[-1]
    days = idx[(idx >= start) & (idx <= end)]
    pos = {t: i for i, t in enumerate(c.columns)}
    rank, dd, sma = S["rank"].values, S["dd"].values, S["sma200"].values
    cv, ov, nc, no = c.values, o.values, nifty.Close.reindex(idx).ffill().values, nifty.Open.reindex(idx).ffill().values
    di = {d: i for i, d in enumerate(idx)}

    holdings: dict[str, dict] = {}     # ticker -> {qty, cost}
    armed: dict[str, int] = {}         # ticker -> number of ladder levels already bought in the current dip
    watch: set = set()
    lots, flows, nflows = [], [], []
    nifty_units = 0.0
    pending: list = []                 # (ticker, units or 'SELL', reason)
    last_month = None
    hist = []
    cash_back = 0.0
    for k, d in enumerate(days):
        i = di[d]
        # 1) execute yesterday's orders at today's open
        for t, u, why in pending:
            j = pos[t]
            px = ov[i, j] if np.isfinite(ov[i, j]) else cv[i, j]
            if not np.isfinite(px) or (u != "SELL" and px > p.max_price * 1.02):
                continue
            if u == "SELL":
                h = holdings.pop(t, None)
                if not h:
                    continue
                val = h["qty"] * px
                net = val - sell_cost(val)
                flows.append((d, net))
                cash_back += net
                lots.append(dict(Date=d, Ticker=t, Action="SELL", Qty=h["qty"], Price=round(px, 2),
                                 Amount=round(net, 2), Reason=why, PnL=round(net - h["cost"], 2)))
                armed.pop(t, None)
                # mirror in NIFTY: sell the same fraction of index units as this position is of the invested cost
                continue
            q = int(u * (max(1, p.rupees // px) if p.rupees > 0 else p.qty))
            if q <= 0:
                continue
            val = q * px
            cost = val + buy_cost(val)
            h = holdings.setdefault(t, dict(qty=0, cost=0.0))
            h["qty"] += q
            h["cost"] += cost
            flows.append((d, -cost))
            npx = no[i] if np.isfinite(no[i]) else nc[i]
            nifty_units += cost / npx
            nflows.append((d, -cost))
            lots.append(dict(Date=d, Ticker=t, Action="BUY", Qty=q, Price=round(px, 2), Amount=round(-cost, 2),
                             Reason=why, PnL=np.nan))
        pending = []
        mv_d = sum(h["qty"] * cv[i, pos[t]] for t, h in holdings.items() if np.isfinite(cv[i, pos[t]]))
        hist.append((d, -sum(f for _, f in flows if f < 0), mv_d + cash_back, nifty_units * nc[i]))
        if d == days[-1]:
            break
        # 2) quarterly watchlist review
        if k == 0 or is_rebalance(idx, d, p.reselect):
            rk = rank[i]
            new_watch = {t for t, j in pos.items() if np.isfinite(rk[j]) and rk[j] <= p.watch}
            if p.sell == "break":
                for t in list(holdings):
                    j = pos[t]
                    weak = not (np.isfinite(rk[j]) and rk[j] <= 2 * p.watch)
                    if weak and np.isfinite(sma[i, j]) and cv[i, j] < sma[i, j]:
                        pending.append((t, "SELL", f"out of top {2 * p.watch} and below 200-day average"))
            if p.starter:
                for t in sorted(new_watch - watch - set(holdings)):
                    pending.append((t, 1, "starter: joined the watchlist"))
            watch = new_watch
        selling = {t for t, u, _ in pending if u == "SELL"}
        # 3) buy signals
        if p.mode == "monthly":
            if d.month != last_month:
                for t in sorted(watch):
                    pending.append((t, 1, "monthly SIP"))
            last_month = d.month
        else:
            for t in watch | set(holdings):
                if t in selling or t not in watch:
                    continue
                j = pos[t]
                x = dd[i, j]
                if not np.isfinite(x):
                    continue
                done = armed.get(t, 0)
                if x > -REARM:
                    armed[t] = 0
                    continue
                reached = sum(x <= -L for L in p.levels)
                if reached > done:
                    u = sum(p.units[done:reached])
                    pending.append((t, u, f"dip {x * 100:.0f}% from 52-week high"))
                    armed[t] = reached
    # 3) value what is left
    i = di[days[-1]]
    mv = 0.0
    open_rows = []
    for t, h in holdings.items():
        px = cv[i, pos[t]]
        val = h["qty"] * px
        mv += val
        open_rows.append(dict(Ticker=t, Qty=h["qty"], AvgCost=round(h["cost"] / h["qty"], 2), Close=round(px, 2),
                              Invested=round(h["cost"], 2), Value=round(val, 2), PnL=round(val - h["cost"], 2),
                              ReturnPct=round((val / h["cost"] - 1) * 100, 1)))
    invested = -sum(f for _, f in flows if f < 0)
    realised_cash = sum(f for _, f in flows if f > 0)
    fl = flows + ([(days[-1], mv)] if mv else [])
    nv = nifty_units * nc[i]
    # NIFTY mirror: same buy cash flows, and whenever we sold we assume the cash stays invested in NIFTY
    nfl = nflows + [(days[-1], nv)]
    L = pd.DataFrame(lots)
    summ = dict(start=days[0], end=days[-1], buys=int((L.Action == "BUY").sum()) if len(L) else 0,
                sells=int((L.Action == "SELL").sum()) if len(L) else 0, invested=invested,
                realised_cash=realised_cash, market_value=mv, nifty_value=nv,
                pnl=realised_cash + mv - invested, nifty_pnl=nv - invested,
                xirr=xirr(fl), nifty_xirr=xirr(nfl), stocks=len(holdings),
                hist=pd.DataFrame(hist, columns=["Date", "Invested", "Value", "Nifty"]).set_index("Date"))
    return L, pd.DataFrame(open_rows), summ
