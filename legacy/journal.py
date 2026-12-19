"""Closed-trade journal: moves a sold position from positions.csv to journal.csv and tracks your real results.

    python journal.py close TCS 4125.5                       # sold all of TCS at ₹4125.50 today
    python journal.py close TCS 4125.5 --date 2026-12-10 --qty 10 --note "target hit"
    python journal.py                                       # your stats: win rate, avg R, expectancy, by strategy

R = net profit ÷ the amount you risked at entry (entry − initial stop) × quantity, after delivery costs.
journal.csv and positions.csv are personal files and are not uploaded to GitHub (.gitignore).
"""
import argparse
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from swing_engine import delivery_costs

ROOT = Path(__file__).parent
POSITIONS = ROOT / "positions.csv"
JOURNAL = ROOT / "journal.csv"
COLS = ["Ticker", "Strategy", "EntryDate", "EntryPrice", "ExitDate", "ExitPrice", "Qty", "InitialStop", "Days",
        "GrossPnL", "Costs", "NetPnL", "R", "ReturnPct", "Note"]


def load() -> pd.DataFrame:
    if not JOURNAL.exists():
        return pd.DataFrame(columns=COLS)
    j = pd.read_csv(JOURNAL)
    for c in ("EntryDate", "ExitDate"):
        j[c] = pd.to_datetime(j[c], errors="coerce")
    return j


def close(ticker: str, price: float, when: str | None, qty: int | None, note: str) -> dict:
    pos = pd.read_csv(POSITIONS)
    key = ticker.upper().replace(".NS", "").replace(".BO", "")
    hit = pos.index[pos.Ticker.astype(str).str.upper().str.replace(r"\.(NS|BO)$", "", regex=True) == key]
    if not len(hit):
        raise SystemExit(f"{ticker} is not in positions.csv")
    i = hit[0]
    p = pos.loc[i]
    held = int(p.Qty)
    q = held if qty is None else min(int(qty), held)
    exit_date = pd.Timestamp(when or date.today())
    entry, stop = float(p.EntryPrice), float(p.Stop)
    gross = (price - entry) * q
    cost = float(delivery_costs(entry, price, q))
    risk = (entry - stop) * q
    row = dict(Ticker=p.Ticker, Strategy=p.Strategy, EntryDate=p.EntryDate, EntryPrice=entry,
               ExitDate=exit_date.date().isoformat(), ExitPrice=price, Qty=q, InitialStop=stop,
               Days=int(np.busday_count(pd.Timestamp(p.EntryDate).date(), exit_date.date())),
               GrossPnL=round(gross, 2), Costs=round(cost, 2), NetPnL=round(gross - cost, 2),
               R=round((gross - cost) / risk, 2) if risk > 0 else np.nan,
               ReturnPct=round((price / entry - 1) * 100, 2), Note=note)
    j = pd.read_csv(JOURNAL) if JOURNAL.exists() else pd.DataFrame(columns=COLS)
    pd.concat([j, pd.DataFrame([row])], ignore_index=True)[COLS].to_csv(JOURNAL, index=False)
    if q >= held:
        pos = pos.drop(index=i)
    else:
        pos.loc[i, "Qty"] = held - q
    pos.to_csv(POSITIONS, index=False)
    return row


def stats(j: pd.DataFrame) -> dict:
    if j.empty:
        return {}
    r = j.R.dropna()
    wins, losses = j[j.NetPnL > 0], j[j.NetPnL <= 0]
    streak = cur = 0
    for v in j.sort_values("ExitDate").NetPnL:
        cur = cur + 1 if v <= 0 else 0
        streak = max(streak, cur)
    w = len(wins) / len(j)
    payoff = wins.NetPnL.mean() / -losses.NetPnL.mean() if len(wins) and len(losses) and losses.NetPnL.mean() < 0 else np.nan
    kelly = w - (1 - w) / payoff if np.isfinite(payoff) and payoff > 0 else np.nan
    return dict(Trades=len(j), WinPct=round(w * 100, 1), AvgR=round(r.mean(), 2) if len(r) else np.nan,
                Expectancy=round(j.NetPnL.mean(), 0), NetPnL=round(j.NetPnL.sum(), 0),
                ProfitFactor=round(wins.NetPnL.sum() / -losses.NetPnL.sum(), 2) if losses.NetPnL.sum() < 0 else np.nan,
                AvgDays=round(j.Days.mean(), 1), Best=round(j.NetPnL.max(), 0), Worst=round(j.NetPnL.min(), 0),
                MaxLosingStreak=streak, Costs=round(j.Costs.sum(), 0),
                HalfKellyPct=round(kelly / 2 * 100, 1) if np.isfinite(kelly) and len(j) >= 30 else np.nan)


def by_strategy(j: pd.DataFrame) -> pd.DataFrame:
    if j.empty:
        return pd.DataFrame()
    return j.groupby("Strategy").agg(Trades=("R", "size"), WinPct=("NetPnL", lambda x: (x > 0).mean() * 100),
                                     AvgR=("R", "mean"), NetPnL=("NetPnL", "sum"), AvgDays=("Days", "mean")
                                     ).round(2).sort_values("NetPnL", ascending=False).reset_index()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("close", help="record a sale")
    c.add_argument("ticker")
    c.add_argument("price", type=float)
    c.add_argument("--date")
    c.add_argument("--qty", type=int)
    c.add_argument("--note", default="")
    a = ap.parse_args()
    if a.cmd == "close":
        row = close(a.ticker, a.price, a.date, a.qty, a.note)
        print(f"Recorded {row['Ticker']}: {row['Qty']} @ {row['ExitPrice']} · net ₹{row['NetPnL']:,.0f} · {row['R']:+}R")
    j = load()
    s = stats(j)
    if not s:
        print("journal.csv is empty. Record a sale with: python journal.py close TICKER PRICE")
        return
    print("\nYOUR RESULTS")
    for k, v in s.items():
        print(f"  {k:16} {v}")
    if s["Trades"] < 30:
        print("  (half-Kelly sizing hint appears after 30 trades)")
    print("\nBY STRATEGY\n" + by_strategy(j).to_string(index=False))


if __name__ == "__main__":
    main()
