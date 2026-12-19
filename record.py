"""Record your real fills so the daily report knows what you hold.

    python record.py buy TCS 15 4125.5               # bought 15 TCS at ₹4125.50 today
    python record.py buy TCS 15 4125.5 --date 2026-12-21
    python record.py sell TCS 4390                   # sold all TCS at ₹4390 → moved to journal.csv
    python record.py                                 # show holdings and realised results

holdings.csv and journal.csv are personal files and are never uploaded to GitHub.
"""
import argparse
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from momentum import buy_cost, sell_cost

ROOT = Path(__file__).parent
HOLDINGS, JOURNAL = ROOT / "holdings.csv", ROOT / "journal.csv"


def _tk(t):
    t = t.upper()
    return t if t.endswith((".NS", ".BO")) else t + ".NS"


def _read(p, cols):
    return pd.read_csv(p) if p.exists() else pd.DataFrame(columns=cols)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("buy"); b.add_argument("ticker"); b.add_argument("qty", type=int); b.add_argument("price", type=float)
    b.add_argument("--date")
    s = sub.add_parser("sell"); s.add_argument("ticker"); s.add_argument("price", type=float); s.add_argument("--date")
    a = ap.parse_args()
    h = _read(HOLDINGS, ["Ticker", "Qty", "BuyDate", "BuyPrice"])
    j = _read(JOURNAL, ["Ticker", "Qty", "BuyDate", "BuyPrice", "SellDate", "SellPrice", "Charges", "NetPnL", "ReturnPct"])
    if a.cmd == "buy":
        t = _tk(a.ticker)
        if t in set(h.Ticker):
            i = h.index[h.Ticker == t][0]
            q0, p0 = h.at[i, "Qty"], h.at[i, "BuyPrice"]
            h.at[i, "BuyPrice"] = round((q0 * p0 + a.qty * a.price) / (q0 + a.qty), 2)
            h.at[i, "Qty"] = q0 + a.qty
        else:
            h = pd.concat([h, pd.DataFrame([dict(Ticker=t, Qty=a.qty, BuyDate=a.date or date.today().isoformat(),
                                                 BuyPrice=a.price)])], ignore_index=True)
        h.to_csv(HOLDINGS, index=False)
        print(f"Recorded buy: {a.qty} {t} @ ₹{a.price}")
    elif a.cmd == "sell":
        t = _tk(a.ticker)
        if t not in set(h.Ticker):
            raise SystemExit(f"{t} is not in holdings.csv")
        r = h[h.Ticker == t].iloc[0]
        bv, sv = r.Qty * r.BuyPrice, r.Qty * a.price
        ch = buy_cost(bv) + sell_cost(sv)
        row = dict(Ticker=t, Qty=int(r.Qty), BuyDate=r.BuyDate, BuyPrice=r.BuyPrice, SellDate=a.date or date.today().isoformat(),
                   SellPrice=a.price, Charges=round(ch, 2), NetPnL=round(sv - bv - ch, 2), ReturnPct=round((a.price / r.BuyPrice - 1) * 100, 2))
        pd.concat([j, pd.DataFrame([row])], ignore_index=True).to_csv(JOURNAL, index=False)
        h = h[h.Ticker != t]
        h.to_csv(HOLDINGS, index=False)
        print(f"Recorded sale: {t} net ₹{row['NetPnL']:+,.0f} ({row['ReturnPct']:+.1f}%)")
        j = pd.read_csv(JOURNAL)
    print(f"\nHolding {len(h)} stocks: {', '.join(h.Ticker.str.replace('.NS', '')) or '—'}")
    if len(j):
        print(f"Closed {len(j)} · win rate {(j.NetPnL > 0).mean() * 100:.0f}% · realised ₹{j.NetPnL.sum():+,.0f} · charges ₹{j.Charges.sum():,.0f}")


if __name__ == "__main__":
    main()
