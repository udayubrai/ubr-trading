# UBR Trading Desk (NSE, delivery only)

## 0. UBR Desk app: watchlists and TradingView-style charts
**One place for everything.** The app opens on **🏠 Home**: daily routine, a card for every report (Quality Accumulator,
watchlist rules check, Kite holdings analysis, Momentum Rotation daily + backtest) with **Open latest ↗**, **▶ Run now**
and older reports, a **"＋ Create <Month> list"** button that saves today's rule top 20 into *Monthly picks*, and tiles
for every watchlist (1-week change, since-added return, BUY count). The numbered .bat files still work on their own.
Folders: Portfolio · Monthly picks · Ideas · Screener lists · Indices · Archive.

Double-click **`0 - START HERE - UBR Desk.bat`**. It opens http://127.0.0.1:8765 in your browser (only this PC can reach it);
it runs in the background, so the small window closes by itself. **⏻ Stop app** on Home stops it; after restarting the PC, double-click again.
* **Folders → watchlists → any number of stocks.** Click the list name (top right) for the folder tree: create, rename,
  move or delete folders and lists. Add stocks with the box under it (NSE, BSE `CFF.BO`, indices `^NSEI`).
* **Charts:** candles, volume, timeframes 1h, 4h, 1D, 1W, 1M. **ƒx Indicators:** SMA ×3, EMA ×2, Bollinger Bands,
  Supertrend, VWAP (intraday), 52W high + add levels, RSI, MACD, Stochastic, ATR, ADX/DMI, each with editable settings.
* **Support & resistance** (`desk/sr.js`, on by default, under ƒx Indicators): zones from clustered swing highs/lows of this
  timeframe plus the next one up (★ = strength); structure (HH/HL/LH/LL, BOS, CHoCH, demand/supply zones); volume profile
  (POC, value area) and VWAP anchored to the major low and high. The strip under the chart applies three rules in order:
  higher timeframe first, wait for a confirming close at the edge, then risk measured to the invalidation level.
  Judged on closed bars only. It is a chart-reading aid: not backtested, and separate from the Accumulator's rules.
* **Tracking:** the list shows 1D/1W/1M/3M/1Y change; **📋 Tracker table** shows every stock in the list with returns,
  *since added* (price recorded when you add a stock), RSI, distance from SMA 50/200 and the 52-week high, volume
  spike and a 60-day sparkline, sortable. Start typing anywhere to jump to a symbol; ↑/↓ move through the list.
* Saved in `desk_data.json` (never committed). Prices: Yahoo Finance, refetched about every 3 hours in the session and again after the close (⟳ to reload).

Two systems. **Start with the Quality Accumulator** (small buys, long holding, add on dips).
The Momentum Rotation further down is for a lump sum.

---

# 1. Quality Accumulator (main system)

Own the best long-run compounders in small pieces (one "unit" = a fixed rupee amount, e.g. ₹5,000, so a ₹150 share
and a ₹12,000 share get the same money). Add more when they fall. Sell only when the long-run story breaks.

## Rules
| # | Rule |
|---|---|
| 0 | **Universe: mid & small caps only.** NIFTY 500 minus the NIFTY 200 (`nifty200.csv`) = 50 mid + 250 small caps, plus `my_stocks.csv`. `--include-n200` puts the big names back. **No stock priced above ₹5,000 a share** (`--max-price`) |
| 1 | **Watchlist** = top 20 by compounder score: 3-year CAGR + 12-month return ÷ volatility + consistency (how often the 1-year return stayed positive). ≥ ₹5 cr daily turnover. Refreshed every quarter (63 trading days) |
| 2 | Live check: skip stocks with ROE < 10%, debt/equity > 1.5 (non-banks) or earnings down > 25% |
| 3 | **Buy 1 unit** when a stock joins the watchlist |
| 4 | **Add on dips:** 1 unit at −10%, 1 at −20%, **2 at −30%** below the 52-week high; re-arms after it recovers to within 5% of the high |
| 5 | **No stop-loss.** Sell everything only at a quarterly review, if the stock fell out of the top 40 **and** is below its 200-day average |
| 6 | Signals at the close, limit order at the next open (close + 1%) |

### Mid & small caps only (NIFTY 200 left out), backtest to 21 Dec 2026
| Period | XIRR % | NIFTY XIRR % | with NIFTY 200 included |
|---|---|---|---|
| Since Jan 2020 | 32.9 | 10.6 | 35.3 |
| Last 5 years | 33.2 | 7.8 | 30.6 |
| Last 3 years | 20.4 | 5.0 | 19.6 |
| Last 12 months | 39.9 | 7.8 | 45.8 |
Rolling 1-year windows: positive 88%, beat NIFTY 88%, worst −2.1%, median +32%.

**Check your watchlists:** `evaluate_lists.py` (or **✓ Check rules** in UBR Desk) scores every stock in your UBR Desk
lists. Its report (`reports/lists_<date>.html`) has a filter panel (min/max on Close, Rank, CAGR3y, Ret1y, FromHigh,
AboveSMA200, RSI, Turnover, ROE, PE, Add1-3, verdict chips, search, quick presets) and every column header sorts.

## Backtest (to 18 Dec 2026, ₹5,000 units, full charges). XIRR = yearly return on money as it went in
| Period | Profit on money put in | XIRR | Same rupees, same days into NIFTY (XIRR) |
|---|---|---|---|
| Since Jan 2020 | +63.2% | **35.4%** | 10.8% |
| Last 5 years | +49.6% | **31.1%** | 8.1% |
| Last 3 years | +22.0% | **19.8%** | 5.4% |
| Last 12 months | **+22.9%** | 50.1% (short holding periods inflate this) | 10.7% (+6.1% profit) |

24 rolling 1-year windows since 2020: positive in 92%, beat NIFTY in 83%.
Adding mid and small caps lifted every period (large-cap-only list: last 12 months +7.1%). **But small caps carry the
biggest survivorship bias:** today's NIFTY 500 includes small caps that got in *because* they already rose. Real
results will be lower, and small caps can fall 40–60% in a bad year. Buying a fixed 1 share instead of fixed rupees
did much worse (since 2020: 14.6% vs 27.9% a year) because a few very expensive shares dominate.
**Treat all numbers as upper bounds.**

Aggressive option: `--watch 10` (10 strongest stocks): higher average (+23% per 1-year window) but bigger swings
and a weak last 3 years.

## Routine
1. After 15:30 double-click **`1 - Quality Accumulator (daily).bat`** (set `--unit` inside it).
2. Click **Chart** on any card or row for a TradingView-style chart: candles, volume, SMA 200, 52-week high,
   the −10/−20/−30% add lines, RSI 14 pane, your buy/sell arrows; timeframes 1h, 4h (last 6 months), 1D, 1W, 1M.
   Your own stocks (`my_stocks.csv`) get their own section with a verdict: BUY/ADD, or WATCH and why not yet.
3. Place the BUY / ADD orders as limit orders for the next open. Skip if it opens above the limit.
4. Record fills from a terminal in this folder: `.\trade buy WELCORP 4 2350` / `.\trade sell WELCORP 4 2600`
   (kept in `my_trades.csv`, never committed). The report then shows your P&L and the next add prices.
5. On the first run you get ~18 starter buys. You can spread them over a few weeks.

---

# 2. Momentum Rotation (lump sum)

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
1. Double-click **`2 - Momentum Rotation lump sum (daily).bat`** (set your capital inside it). The dashboard says whether today is a rebalance day.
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

Monthly, run **`3 - Momentum Rotation backtest.bat`**: backtest since 2018, the robustness tables, and a complete
12-month paper-trade ledger with balance sheet.

## Files
| File | What |
|---|---|
| `desk_app.py`, `desk/index.html` | UBR Desk app: local server + TradingView-style watchlist UI |
| `accumulate.py`, `invest.py` | Quality Accumulator: rules + backtester, daily report + trade log |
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

## Live prices from HDFC Securities InvestRight (optional, read only)

Press **Live prices** at the top of UBR Desk and follow the steps:

1. Sign in at https://developer.hdfcsec.com/ and create an app, then activate it under My Apps.
   HDFC refuses local addresses, so the redirect URL must be a public https page of your own. It also asks for your public IP.
2. **Open the key file**, paste the API key and secret, save and close.
3. **Log in to InvestRight** on HDFC's own page, once each trading day.
4. You land on your redirect page: copy its whole address, paste it into the panel and press **Finish login** (within 15 minutes).

Prices for the open list refresh every 5 seconds while the market is open. Chart history, indices and any stock
InvestRight does not list stay on Yahoo. A live price more than 25% away from Yahoo's last price is not shown.
**Update my holdings** copies quantity and average cost into Invest Right > Equity portfolio and never removes a stock.

`investright.py` can only finish a login, read prices and read holdings; it has no order code. The key, secret and
day token are kept in `%LOCALAPPDATA%\UBRDesk`, outside this folder. The day token is a login: do not share that folder.

## Support and resistance on the chart: Simple, Detailed, Off

The **Levels** button above the chart switches between three views. **Simple** (default) shows only the zone the price
is in, the nearest support, the nearest resistance and, when price is at support, the "wrong below" level.
**Detailed** adds every zone, market structure, supply and demand, volume profile and anchored VWAP. The levels are the same in both.

### Skip the copy and paste (one-time setup)

`docs/index.html` is a small page that hands HDFC's one-time login code straight back to UBR Desk on the same PC.

1. Push this repo. On GitHub: Settings > Pages > Deploy from a branch > `main` and `/docs` > Save.
2. Wait until `https://<your-user>.github.io/<repo>/` shows "UBR Desk".
3. In HDFC's My Apps, set that address as the app's Redirect URL.

You still sign in with your password and OTP yourself. The code cannot be used without your API secret, which stays on your PC.
