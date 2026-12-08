"""Command-line report (good for scheduling).

    python run_report.py --mode Weekly --exchange NSE
    python run_report.py --mode Monthly --no-ai
Writes reports/swing_<mode>_<date>.xlsx and prints the top picks.
"""
import argparse
import webbrowser
from datetime import date
from pathlib import Path

import pandas as pd

from html_report import build as build_html
from screener import MODES, Settings, run

ap = argparse.ArgumentParser()
ap.add_argument("--mode", choices=list(MODES), default="Weekly")
ap.add_argument("--exchange", choices=["NSE", "BSE"], default="NSE")
ap.add_argument("--per-sector", type=int, default=5)
ap.add_argument("--no-ai", action="store_true")
ap.add_argument("--no-fundamentals", action="store_true")
ap.add_argument("--refresh", action="store_true")
ap.add_argument("--open", action="store_true", help="open the HTML dashboard when done")
a = ap.parse_args()

res = run(Settings(mode=a.mode, exchange=a.exchange, per_sector=a.per_sector,
                   use_ai=not a.no_ai, use_fundamentals=not a.no_fundamentals, refresh=a.refresh),
          progress=lambda m, f: print(f"[{f:4.0%}] {m}"))

out = Path(__file__).parent / "reports"
out.mkdir(exist_ok=True)
path = out / f"swing_{a.mode.lower()}_{a.exchange}_{date.today()}.xlsx"
with pd.ExcelWriter(path, engine="openpyxl") as xw:
    res["picks"].to_excel(xw, sheet_name="Top picks", index=False)
    res["sectors"].to_excel(xw, sheet_name="Sectors")
    res["all"].to_excel(xw, sheet_name="All stocks", index=False)

pd.set_option("display.width", 220, "display.max_columns", 20)
print(f"\nMarket: {res['regime']}\nAI: {res['ai']}\nMissing symbols: {res['missing']}\n")
cols = ["Sector", "Ticker", "Close", "Score", "AI_Prob", "Setup", "Entry", "StopLoss",
        "Target1", "Target2", "RR_T2", "Flags"]
print(res["picks"][cols].to_string(index=False))
html_path = path.with_suffix(".html")
html_path.write_text(build_html(res), encoding="utf-8")
print(f"\nSaved: {path}\nDashboard: {html_path}")
if a.open:
    webbrowser.open(html_path.resolve().as_uri())
