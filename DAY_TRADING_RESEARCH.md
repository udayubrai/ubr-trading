# Day-trading research: what 7 open-source GitHub projects do

I reviewed these projects in December 2026 and re-implemented their rules in `intraday.py` and `day_report.py`.
All numbers below are as reported by each project's own README or code. None of them were verified independently.

| Repo | Market / data | What's worth taking | Reported result |
|---|---|---|---|
| [mathewOracle/india-stock-picker](https://github.com/mathewOracle/india-stock-picker) | NSE, yfinance 5m | **7-setup playbook**: ORB, VWAP pullback, Gap-and-Go, Gap-fill, CPR trend day, PDH/PDL break, VWAP ±2σ reversion. Time rules: enter only between 09:30 and 14:45. Stop at least 1 ATR. R:R at least 1.5. | Author's own note: the intraday setups have "~0 gross edge" |
| [PravarAgarwal/intraday-trading-research](https://github.com/PravarAgarwal/intraday-trading-research) | NSE (RELIANCE), Upstox 5m | ORB built from 09:15–09:45 + VWAP + EMA200 + volume 1.2× its 20-bar average. Fill on the next bar's open. One trade per day. Square off at 15:15. | 16 trades, 68.8% win rate, PF 2.84. The author says this sample is too small |
| [AI-TECH-IO/nse-pro-desk](https://github.com/AI-TECH-IO/nse-pro-desk) | NSE, Yahoo 5m | 15-min ORB, long only. Pre-filter: previous day green, price above VWAP, EMA9 > EMA21, daily uptrend, RSI ≤ 78. Stop at the OR midpoint (minimum 0.5%), target 2R. Risk-based sizing. **Indian fee calculator** | Shows a 60-day ORB win % per stock |
| [dejies/intraday-screener](https://github.com/dejies/intraday-screener) | NSE, Dhan feed | Same-slot **relative volume**. Strong-momentum filter: RVOL > 2.5, sector RS, MACD, ADX > 20. Early breakout of OR, PDH or a consolidation range. Stop 1.5×ATR(5m). Square off at 15:15 | No backtest published |
| [haridutt12/indian-stock-screener](https://github.com/haridutt12/indian-stock-screener) | NSE, yfinance 5m | Adds **Camarilla S3 bounce / R3 rejection**, VWAP reclaim, Supertrend flip, and an EMA 9/21 cross. Minimum stop 0.5% | No backtest published |
| [KevinG-TSG-AlgoTrading/Intraday_Python_Trading](https://github.com/KevinG-TSG-AlgoTrading/Intraday_Python_Trading) | US, Alpaca | 200-EMA momentum: 50% scale-out at 1R, then move stop to breakeven and trail on the prior 5-minute low | 1,210 trades, 49.4% win rate, +$21.9 per trade |
| [mhusaynh/daytrade-lab](https://github.com/mhusaynh/daytrade-lab) | US, 5 years of 5-minute bars | Rigorous walk-forward test that includes costs | **No intraday strategy beat buy-and-hold after costs.** ORB returned −3.8%/yr against +17.1%/yr for buy-and-hold |

## What this means in practice
1. Most day-trading setups have very little raw edge, and costs (brokerage, STT, slippage) eat most of it.
   That is why this tool **backtests every setup on the last ~60 sessions, net of Zerodha-style MIS costs**.
   It flags a live signal as *Validated* only when its setup has positive net expectancy over at least 30 trades.
2. Indian intraday cost model used (from nse-pro-desk and intraday-screener; check against your broker's current charge sheet):
   - Brokerage: the lower of ₹20 or 0.03% per order.
   - STT: 0.025% on the sell side.
   - Exchange charge: 0.00297%.
   - SEBI fee: ₹10 per crore.
   - Stamp duty: 0.003% on the buy side.
   - GST: 18% on brokerage + exchange + SEBI charges.
   - Slippage: 3 bps per side.
3. Common risk rules across the projects:
   - Risk 0.5–1% of capital per trade.
   - Enter only between 09:30 and 14:45.
   - Square off by 15:15.
   - Assume the stop was hit first when a bar touches both stop and target.
   - Enter on the next bar's open, not on the signal bar's close.
