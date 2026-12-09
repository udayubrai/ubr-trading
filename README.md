# NSE / BSE Swing Trading Screener

> **Start here for daily swing trading:** follow [SWING_PROCESS.md](SWING_PROCESS.md).
> - `Run Swing Tuning.bat`: run it once, then monthly.
> - `Run Daily Swing Report.bat`: run it every day after 15:30.
>
> The report gives buy limit, stop-loss, target and holding period for new trades, plus HOLD/SELL actions for
> your open positions. Its strategies come from a 10-year walk-forward backtest after all costs
> (`swing_engine.py`, `swing_tune.py`, `swing_daily.py`).

A dashboard that scans about 180 liquid NSE/BSE stocks in 10 sectors. It scores each one on
technicals, fundamentals and a machine-learning model, and returns the **top 5 per sector**, each with an
**entry, stop-loss, two targets, an exit rule and a time-exit date**. It runs in weekly (about 2-week) or
monthly (about 1-month) swing mode on the latest end-of-day data.

> Educational and research tool. It is **not** investment advice. Back-test it, paper-trade it, and size
> positions yourself.

## Setup (Windows)
```powershell
cd swing_screener
py -3 -m venv C:\venvs\swing        # keep the venv path short (Windows long-path limit)
C:\venvs\swing\Scripts\python -m pip install -r requirements.txt
```

## Option A: one-click HTML dashboard (recommended, no server needed)
Double-click **`Run Weekly Report.bat`** or **`Run Monthly Report.bat`**. The run takes about a minute. It writes
`reports/swing_<mode>_<exchange>_<date>.html` and `.xlsx`, then opens the dashboard in your browser.
The dashboard shows market regime, AI model quality, the top 5 per sector with the full trade plan, and
expandable candlestick charts with EMAs, entry/stop/targets, liquidity-sweep markers, volume and RSI.

Command-line equivalent:
```powershell
C:\venvs\swing\Scripts\python run_report.py --mode Weekly --exchange NSE --open
C:\venvs\swing\Scripts\python run_report.py --mode Monthly --exchange BSE --no-ai
```
To run it automatically, schedule a `.bat` file with Windows Task Scheduler on Friday evening (weekly) or the
last trading day of the month (monthly).

## Day trading (intraday) report
Double-click **`Run Day Trading Report.bat`**, or run `python day_report.py --risk 1000 --capital 100000`.
It does four things:
1. Downloads 60 sessions of 5-minute bars for every liquid stock (20-day average turnover of at least ₹50 cr).
2. Runs 18 intraday setups drawn from open-source GitHub projects: ORB, VWAP pullback, Gap & Go, gap fill,
   CPR trend day, PDH/PDL break, VWAP ±2σ reversion, Camarilla S3/R3, and RVOL momentum. Each has a long and a short version.
3. **Backtests every setup net of Indian MIS costs**. A setup is marked *Validated* only when it has at least
   30 trades and a positive average net R.
4. Lists the last session's signals (live ones during market hours), plus a watchlist with
   CPR, pivot, Camarilla and PDH/PDL levels and long/short trigger plans.

The output is `reports/daytrade_<date>_<time>.html` plus `.xlsx`.

**Tuning (run once a week):** `python tune.py` takes about 2 minutes. For each setup it tries 144 combinations:
- Entry window: all day, or morning only.
- Direction filter: none, the stock's own daily trend, or NIFTY's daily trend.
- Minimum relative volume.
- Stop: 1, 1.5 or 2 ATR.
- Target: next level, 2R, 3R, or hold to 15:15.

It picks the best combination on the first 60% of sessions and reports the untouched last 40%. The day report then uses these
tuned rules. Each setup gets one of three statuses:
- **Validated**: profitable after costs on the unseen sessions.
- **Waiting**: needs a NIFTY downtrend that the test period didn't have.
- **Rejected**.

The full grid is saved to `reports/tuning_grid.csv`.
See `DAY_TRADING_RESEARCH.md` for what each GitHub project does and the evidence behind it.

## Option B: interactive Streamlit app (adjust filters live)
```powershell
C:\venvs\swing\Scripts\python -m streamlit run app.py
```
Open http://localhost:8501, choose settings in the sidebar and press **Run report**.
Note: on this PC, Python's local (loopback) sockets are currently blocked, likely by security or firewall
software, so Streamlit hangs at startup. Use Option A, or ask IT to allow Python on localhost.

## What gets checked
| Block | Points | Indicators |
|---|---|---|
| Trend | 25 | EMA 9/21/50/100/200 stack, EMA200 slope, Supertrend (10,3), weekly EMA10/30 |
| Momentum | 20 | RSI(14), MACD (12,26,9) histogram, ADX/DMI, Stochastic RSI |
| Volume | 15 | Volume surge vs 20-day average, OBV vs its EMA, up-day volume share, MFI |
| Setup | 10 | **Liquidity sweep** (wick below the swing low that closes back above), Bollinger squeeze breakout, 52-week-high proximity, pullback to EMA21 |
| Relative strength | 10 | 1-month and 3-month return vs NIFTY 50 |
| Fundamentals | 20 | ROE, debt/equity, revenue growth, EPS growth, P/E sanity |
| AI | 30% blend | Gradient-boosting classifier trained on the universe's own 3-year history (triple-barrier label: target hit before stop) |

**Hard filters** (a stock with any of these is flagged as not "Eligible" and ranked below eligible ones):
average turnover below ₹10 cr, price below EMA200, RSI above 78, or a downtrend.

**Trade plan logic**
* **Breakout**: close within 2% of the 20-day high on volume. Buy-stop just above the high.
* **Pullback-to-EMA21**: price within 1 ATR of EMA21. Buy zone runs from EMA21 to the close.
* **Trend-continuation**: limit order 0.5 ATR below the close.
* Stop-loss is 1.5×ATR (weekly) or 2×ATR (monthly), or just under the nearest swing support.
* T1 / T2 are 1.5R / 2.5R (weekly) or 2R / 3.5R (monthly).
* Exit when price closes below EMA21 (weekly mode) or below the 10-week EMA (monthly mode), or on the time-exit date.

## Advanced (Tier 1) additions
| Area | What | Where | Tested? |
|---|---|---|---|
| Forensic & quality | Piotroski F-Score, Altman Z'' (emerging-market), Beneish M-Score, cash conversion (CFO/NI), accruals, 5-step DuPont, ROIC vs 12% hurdle → 0-100 quality score + red flags | `quality.py` | No: Yahoo keeps only ~4 years of statements. Shown as context; it adjusts the screener's fundamental points by −5…+4 |
| New swing setups | Minervini trend template + VCP breakout, TTM Squeeze (Bollinger inside Keltner), Ichimoku cloud breakout, RSI regular & hidden bullish divergence, anchored VWAP (from 6-month low) reclaim, Fibonacci 50-61.8% pullback, Mansfield RS stage-2 breakout | `indicators.py`, `swing_engine.py` | Yes, 10-year walk-forward. Divergences failed; the rest validated on Weeks and/or Months |
| Market filters | % of stocks above 200-DMA, India VIX, new highs vs lows | `swing_engine.market_context`, `rotation.breadth_now` | Yes. As trade filters they lowered results (+0.123R vs +0.154R), so they are dashboard context only |
| Relative strength | Mansfield RS per stock; sector rotation graph (RRG-style RS-Ratio / RS-Momentum) | `rotation.py` | Display only |
| Portfolio backtest | One account, max positions, sector cap, risk-based sizing, costs; CAGR, Sharpe, Sortino, max drawdown, Calmar vs NIFTY | `portfolio.py` → `reports/portfolio_backtest.html` | Out-of-sample 2019 → today |
| Trade journal | Close trades, real win rate / R / expectancy / half-Kelly hint | `journal.py`, `Close a Trade.bat` | n/a |

## Customise
* `universe.py`: add or remove symbols and sectors. Symbols are NSE codes without a suffix.
* `screener.py` → `MODES` / `Settings`: horizons, ATR multiples, filters, AI weight.
* `screener.py` → `_score_*`: scoring weights.

## Known limits
* Yahoo Finance end-of-day data can lag by a day. Its fundamentals are sometimes missing or stale for Indian stocks.
* The AI model's edge is small. Check the out-of-sample AUC and win rates shown on the dashboard. An AUC of
  about 0.53–0.55 is a mild tilt, not a crystal ball.
* There are no delivery-percentage, FII/DII, pledged-share or option-chain inputs. Those need a paid or NSE-scraped data feed.
* Elliott Wave, Wyckoff and harmonic patterns are left out on purpose: they are subjective and code versions are unreliable.
