# UBR Trading Desk: Momentum Rotation (NSE, delivery only)

A simple, rules-based portfolio for holding periods of weeks to months. No intraday, no tips, few indicators.

**The idea:** stocks that have risen most steadily over the last 6–12 months tend to keep outperforming for a while
(the same family of rules as NSE's Nifty200 Momentum 30 index). Hold the 15 strongest, equal money in each,
replace a stock only when it clearly weakens, and stop buying when the whole market is in a downtrend.

## The rules (all of them)
| # | Rule |
|---|---|
| 1 | **Score** = average of the z-scores of 6-month return ÷ volatility and 12-month return ÷ volatility (steady risers beat jumpy ones) |
| 2 | **Eligible** only if: above its 200-day average, within 25% of its 52-week high, ≥ ₹10 cr average daily turnover |
| 3 | **Hold 15 stocks**, equal money each, max 4 from one sector |
| 4 | **Every 10 NSE trading days** (fortnightly): sell any holding ranked below 30 or no longer eligible; buy the best-ranked replacements |
| 5 | **No new buys** while NIFTY 50 is below its 200-day average (existing holdings follow rule 4) |
| 6 | Signals at the close, orders at the next day's open. No stop-loss orders, no targets: rule 4 is the exit |

## Backtest (data to 18 Dec 2026, full delivery charges)
| | Momentum rotation | NIFTY 50 |
|---|---|---|
| Return per year since Dec 2017 | 24.3% (21.6–28.2% depending on the rebalance start day) | 10.5% |
| Worst drop from a peak | −26.7% | −38.4% |
| **Last 12 months, ₹10 lakh fresh start** | **+6.7% (+₹67,417); +0.6% to +23.0% across start days** | −0.3% |

Losing years happen: 2018 and 2025 were negative. **The stock list is today's (survivorship bias)**, which flatters
momentum strategies a lot, so treat these numbers as an upper bound. Rules were chosen as the stable middle of a
grid (10/15/20 stocks × weekly/fortnightly/monthly × regime rule), not the single best result: 10 stocks lost money
in the last year, 15–20 made money in every variant tested.

## Daily routine (5 minutes after 15:30)
1. Double-click **`1 - Daily Report.bat`** (set your capital inside it). The dashboard says whether today is a rebalance day.
2. **Not a rebalance day:** nothing to do.
3. **Rebalance day:** at tomorrow's 09:15 open, first sell the rows marked SELL (market order), then place the BUY
   limit orders (limit = today's close + 1%; skip any stock that opens above it). Orders are also in `reports/orders_<date>.csv`.
4. Record each fill so the report knows what you hold:
   ```
   python record.py buy LAURUSLABS 24 2731.5
   python record.py sell TCS 4390
   ```
   (or edit `holdings.csv`: Ticker, Qty, BuyDate, BuyPrice). Sales go to `journal.csv` with charges and net P&L.
5. **First time:** with an empty `holdings.csv` the report lists a full 15-stock starting portfolio.

Monthly, run **`2 - Backtest and Paper Trade.bat`**: backtest since 2018, the robustness tables, and a complete
12-month paper-trade ledger with balance sheet.

## Files
| File | What |
|---|---|
| `momentum.py` | signals, rules and the portfolio backtester (costs: STT, stamp, exchange, SEBI, GST, DP ₹15.93, 5 bps slippage) |
| `daily.py` | daily dashboard and orders |
| `backtest.py` | backtest, robustness checks, 12-month paper trade |
| `record.py` | record your buys and sells |
| `data.py`, `universe.py`, `theme.py` | Yahoo Finance data (cached daily), the ~180-stock list, report styling |
| `legacy/` | the previous signal-based swing system and day-trading tools (still runnable) |

## Setup
Python 3.11+ and `pip install -r requirements.txt`. The launchers use `C:\venvs\swing\Scripts\python.exe`;
set the `PY` environment variable to use another Python.

## Honest limits
* Yahoo Finance end-of-day data can lag or be wrong. Check prices on your broker before ordering.
* Momentum has sharp losing spells (March 2026: −12.8% in one month). Size this system so a −30% drop is bearable.
* Educational tool, not investment advice.
