"""UBR Momentum Rotation: signals and portfolio backtester (delivery / CNC, long only).

Idea (the same family as NSE's Nifty200 Momentum 30 index): stocks that have risen most steadily over the
last 6-12 months tend to keep outperforming for a while. Hold the strongest few, equal-weighted, replace them
only when they clearly weaken, and step aside when the whole market is in a downtrend.

Only five inputs, all computed from daily closes:
  1. momentum score   = average of the cross-sectional z-scores of (6-month return ÷ volatility) and
                        (12-month return ÷ volatility); volatility = annualised std of daily returns, 1 year
  2. trend filter     = close above its 200-day average
  3. near highs       = close within 25% of its 52-week high
  4. liquidity        = 20-day average traded value ≥ ₹10 crore
  5. market regime    = NIFTY 50 above its 200-day average

Execution: rank at the close on a rebalance day, trade at the next day's open, equal money per stock,
full delivery charges, no leverage.
"""
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from data import get_prices
from universe import BENCHMARK, SECTORS, to_ticker

SECTOR_OF = {to_ticker(s): sec for sec, names in SECTORS.items() for s in names}
MIN_TURNOVER_CR = 10.0
NEAR_HIGH = 0.75
SLIPPAGE = 0.0005     # 5 bps per side
ANCHOR = pd.Timestamp("2018-01-01")   # rebalance calendar: every `rebalance` NSE trading days counted from here


def is_rebalance(index: pd.DatetimeIndex, day, every: int) -> bool:
    a = index.searchsorted(ANCHOR)
    return (index.get_loc(day) - a) % every == 0


def next_rebalance(index: pd.DatetimeIndex, every: int) -> int:
    """Trading days from the last bar until the next rebalance close (0 = the last bar is one)."""
    a = index.searchsorted(ANCHOR)
    return (-(len(index) - 1 - a)) % every


@dataclass
class Params:
    n: int = 15                 # stocks held
    rebalance: int = 10         # trading days between rebalances (5 = weekly, 10 = fortnightly, 21 = monthly)
    buffer: float = 2.0         # keep a holding while its rank ≤ buffer × n
    regime: str = "nobuy"       # off | nobuy (no new buys in a NIFTY downtrend) | exit (sell everything)
    max_sector: int = 4         # max holdings from one sector

    def label(self) -> str:
        return f"{self.n} stocks · every {self.rebalance}d · keep top {int(self.buffer * self.n)} · regime {self.regime}"


# ------------------------------------------------------------------------------- data
def load(period: str = "10y", refresh: bool = False):
    tickers = [to_ticker(s) for sec in SECTORS.values() for s in sec]
    px = get_prices(tickers + [BENCHMARK], period=period, refresh=refresh)
    nifty = px.pop(BENCHMARK)
    idx = nifty.index
    f = lambda col: pd.DataFrame({t: df[col] for t, df in px.items()}).reindex(idx)
    P = dict(open=f("Open"), high=f("High"), low=f("Low"), close=f("Close").ffill(limit=5), volume=f("Volume"))
    return P, nifty


# ---------------------------------------------------------------------------- signals
def signals(P: dict, nifty: pd.DataFrame) -> dict:
    c = P["close"]
    r = c.pct_change(fill_method=None)
    vol = r.rolling(252, min_periods=200).std() * np.sqrt(252)
    r6, r12 = c / c.shift(126) - 1, c / c.shift(252) - 1

    def z(x):
        return x.sub(x.mean(axis=1), axis=0).div(x.std(axis=1), axis=0)
    score = (z(r6 / vol) + z(r12 / vol)) / 2
    sma200 = c.rolling(200, min_periods=200).mean()
    hi252 = P["high"].rolling(252, min_periods=200).max()
    turnover = (c * P["volume"]).rolling(20).mean() / 1e7
    eligible = (c > sma200) & (c >= NEAR_HIGH * hi252) & (turnover >= MIN_TURNOVER_CR) & score.notna()
    rank = score.where(eligible).rank(axis=1, ascending=False)
    nc = nifty.Close
    regime_ok = nc > nc.rolling(200).mean()
    return dict(score=score, rank=rank, eligible=eligible, regime_ok=regime_ok, r6=r6, r12=r12, vol=vol,
                sma200=sma200, hi252=hi252, turnover=turnover)


# ------------------------------------------------------------------------------ costs
def buy_cost(value):
    exch = 0.0000307 * value                       # exchange + SEBI
    return 0.001 * value + 0.00015 * value + exch + 0.18 * exch + SLIPPAGE * value


def sell_cost(value):
    exch = 0.0000307 * value
    return 0.001 * value + exch + 0.18 * exch + 15.93 + SLIPPAGE * value   # STT + DP charge ₹15.93


# --------------------------------------------------------------------------- backtest
def backtest(P: dict, S: dict, p: Params, capital: float = 1_000_000, start=None, end=None):
    """Returns (daily equity frame, trade ledger)."""
    c, o = P["close"], P["open"].fillna(P["close"])
    dates = c.index[c.index >= (start or S["score"].dropna(how="all").index[0] + pd.Timedelta(days=1))]
    if end is not None:
        dates = dates[dates <= end]
    cash, hold, trades, curve = capital, {}, [], []
    pending = None          # (sells, buys) decided at yesterday's close, executed at today's open
    rank, elig, regime = S["rank"], S["eligible"], S["regime_ok"]
    for k, day in enumerate(dates):
        # ---- execute yesterday's decisions at today's open
        if pending is not None:
            sells, buys = pending
            for t in sells:
                h = hold.pop(t)
                px = o.at[day, t]
                if not np.isfinite(px):
                    px = c.at[day, t]
                val = h["qty"] * px
                cost = sell_cost(val)
                cash += val - cost
                trades.append(dict(Ticker=t, Sector=SECTOR_OF.get(t, ""), BuyDate=h["date"], BuyPrice=h["px"], Qty=h["qty"],
                                   SellDate=day, SellPrice=px, BuyValue=h["qty"] * h["px"], SellValue=val,
                                   Charges=h["cost"] + cost, Reason=h.get("why_out", "")))
            equity = cash + sum(h["qty"] * c.at[day, t] for t, h in hold.items())
            slots = p.n - len(hold)
            for t in buys[:max(slots, 0)]:
                px = o.at[day, t]
                if not np.isfinite(px):
                    continue
                target = min(equity / p.n, cash / (1 + 0.002))
                qty = int(target // px)
                if qty < 1:
                    continue
                cost = buy_cost(qty * px)
                cash -= qty * px + cost
                hold[t] = dict(qty=qty, px=px, date=day, cost=cost)
            pending = None
        equity = cash + sum(h["qty"] * c.at[day, t] for t, h in hold.items())
        curve.append(dict(Date=day, Equity=equity, Cash=cash, Holdings=len(hold)))
        # ---- decide at today's close
        if not is_rebalance(c.index, day, p.rebalance) or day == dates[-1]:
            continue
        rk, el = rank.loc[day], elig.loc[day]
        mkt = bool(regime.loc[day]) if p.regime != "off" else True
        sells = []
        for t, h in hold.items():
            if p.regime == "exit" and not mkt:
                h["why_out"] = "NIFTY below 200-DMA"
            elif not bool(el.get(t, False)):
                h["why_out"] = "Lost trend / fell >25% from high"
            elif rk.get(t, np.inf) > p.buffer * p.n:
                h["why_out"] = f"Rank fell below {int(p.buffer * p.n)}"
            else:
                continue
            sells.append(t)
        buys = []
        if mkt:
            keep = [t for t in hold if t not in sells]
            per_sec = pd.Series([SECTOR_OF.get(t, "") for t in keep]).value_counts().to_dict()
            for t in rk.dropna().sort_values().index:
                if len(keep) + len(buys) >= p.n:
                    break
                if t in hold:
                    continue
                s = SECTOR_OF.get(t, "")
                if per_sec.get(s, 0) >= p.max_sector:
                    continue
                per_sec[s] = per_sec.get(s, 0) + 1
                buys.append(t)
        if sells or buys:
            pending = (sells, buys)
    eq = pd.DataFrame(curve).set_index("Date")
    last = dates[-1]
    for t, h in hold.items():     # open positions, marked at the last close
        px = c.at[last, t]
        trades.append(dict(Ticker=t, Sector=SECTOR_OF.get(t, ""), BuyDate=h["date"], BuyPrice=h["px"], Qty=h["qty"],
                           SellDate=pd.NaT, SellPrice=px, BuyValue=h["qty"] * h["px"], SellValue=h["qty"] * px,
                           Charges=h["cost"], Reason="OPEN"))
    T = pd.DataFrame(trades)
    if len(T):
        T["NetPnL"] = T.SellValue - T.BuyValue - T.Charges
        T["ReturnPct"] = (T.SellPrice / T.BuyPrice - 1) * 100
        T["Days"] = [np.busday_count(a.date(), (b if pd.notna(b) else last).date()) for a, b in zip(T.BuyDate, T.SellDate)]
    return eq, T


def metrics(eq: pd.Series, rf: float = 0.065) -> dict:
    r = eq.pct_change().dropna()
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1
    dd = (eq / eq.cummax() - 1).min()
    sd = r.std() * np.sqrt(252)
    down = r[r < 0].std() * np.sqrt(252)
    return dict(CAGR=cagr * 100, MaxDD=dd * 100, Vol=sd * 100,
                Sharpe=(r.mean() * 252 - rf) / sd if sd > 0 else np.nan,
                Sortino=(r.mean() * 252 - rf) / down if down > 0 else np.nan,
                Calmar=cagr / -dd if dd < 0 else np.nan, Total=(eq.iloc[-1] / eq.iloc[0] - 1) * 100)


def yearly(eq: pd.Series) -> pd.Series:
    y = eq.resample("YE").last()
    first = eq.iloc[0]
    out = y.pct_change()
    out.iloc[0] = y.iloc[0] / first - 1
    out.index = out.index.year
    return out * 100


__all__ = ["Params", "load", "signals", "backtest", "metrics", "yearly", "asdict", "SECTOR_OF"]
