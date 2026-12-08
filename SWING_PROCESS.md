# Daily swing-trading process: step by step

Swing trades here are delivery (CNC) only: you buy, hold for days to months, then sell. There is **no intraday**.
The system picks stocks with 10 classic swing setups. Each setup was tested over 10 years with an expanding
walk-forward, after all Indian delivery costs. Only strategies that stayed profitable on years they had not been tuned on are traded.

---

## A. One-time setup
1. Install Python and the packages (see README). The `.bat` files use `C:\venvs\swing`.
2. Run **`Run Swing Tuning.bat`**. It takes about a minute and writes `swing_params.json`.
3. Decide two numbers and pass them in `Run Daily Swing Report.bat`:
   - `--capital`: the money set aside for swing trading. The default is ₹10,00,000.
   - `--risk-pct`: the share of capital you lose if a stop-loss is hit. The default is 1%. Use 0.5% while learning.
   - Optionally, `--max-positions` (default 10).

## B. Every trading day, after 15:30 (about 10 minutes)
1. **Run `Run Daily Swing Report.bat`.** The dashboard opens with today's action list at the top.
2. **Read the banner.**
   - If the NIFTY regime is *Downtrend*, take fewer new buys.
   - If the *Strategy health warning* shows, halve `--risk-pct`.
3. **Handle exits first** (the *Open positions* table):
   - `SELL — stop-loss hit` or `SELL — target hit`: your GTT order should already have sold it. If not, sell at tomorrow's open.
   - `SELL at tomorrow's open — closed below EMA21 / time exit`: place a sell order for the 09:15 open.
   - `HOLD — raise stop-loss to X`: change your GTT stop-loss to X. Only ever raise a stop, never lower it.
4. **Plan new buys** (the *New buys for tomorrow* table). For each row you get:
   - **BuyLimit**: place a LIMIT buy at this price for the open. If the stock opens higher, skip it; don't chase.
   - **Qty**: already sized so that hitting the stop loses about `risk-pct` of capital.
   - **Stop**: the stop-loss price. **Target**: where to sell (3R for most strategies).
   - **MaxHoldDays**: sell anyway after this many trading days if neither stop nor target was hit.
   - Open the chart under each row to check that the setup looks sensible, for example no earnings result due tomorrow.

## C. Next morning, 09:15–09:30
1. Place the limit buys. Orders that don't fill are cancelled for the day.
2. When a buy fills, **immediately place a GTT OCO order on Zerodha/Kite**: stop-loss at **Stop**, target at **Target**.
   For rule-based exits (EMA21 or trail), place a GTT stop-loss only.
3. Add the filled trade to `positions.csv`. Copy the row from `reports/swing_orders_<date>.csv`
   and fill in the real `EntryDate` (YYYY-MM-DD) and `EntryPrice`.
4. When you sell, delete that row from `positions.csv`. Keep your own log for tax and review.

## D. Every weekend (5 minutes)
- Re-run `Run Swing Tuning.bat` monthly, or weekly if you like, so parameters use the latest data.
- Review closed trades. Compare your results with the strategy's AvgNetR and Win% in the *Strategies* table.

## E. Risk rules (non-negotiable)
| Rule | Default |
|---|---|
| Risk per trade | 1% of capital (0.5% while learning or in a health warning) |
| Max capital in one stock | 20% |
| Max open positions | 10 |
| Max new buys per sector per day | 2 |
| Never average down, never move a stop lower | always |
| Skip a buy that gaps above BuyLimit | always |

## F. What the numbers mean
- **R** is the amount you risk on a trade (entry − stop). +0.3R average means ₹3,000 profit per ₹10,000 risked, after costs.
- **Win%** is usually 40–50%. Winners at 3R pay for several 1R losers, so a 45% win rate is healthy.
- **PositiveYears** is how many of the 8 out-of-sample years (2019–2026) the strategy made money.
- Every validated strategy lost money in 2022 and in 2026 so far. **Expect losing stretches of months.**

## G. Honest limits
- Backtests use **today's** list of large and mid caps (survivorship bias), so real results will be lower.
- Results are per trade. Your capital limits which signals you can take.
- Yahoo data can lag or be wrong. Check prices on Kite before ordering.
- This is an educational tool, not investment advice.
