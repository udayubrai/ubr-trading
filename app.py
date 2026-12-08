"""Streamlit dashboard.  Run:  streamlit run app.py"""
import io
from datetime import date

import streamlit as st

from charts import trade_chart
from screener import MODES, Settings, run
from universe import SECTORS

st.set_page_config(page_title="NSE/BSE Swing Screener", layout="wide", page_icon="📈")
st.title("📈 NSE / BSE Swing Trading Screener")
st.caption("Technical + fundamental + AI scoring · top picks per sector · entry, stop-loss and targets. "
           "Educational tool, not investment advice. Verify every trade yourself.")

with st.sidebar:
    st.header("Report settings")
    mode = st.radio("Swing horizon", list(MODES), horizontal=True,
                    help="Weekly ≈ 2-week hold (10 trading days). Monthly ≈ 1-month hold (22 days).")
    exchange = st.radio("Exchange feed", ["NSE", "BSE"], horizontal=True)
    sectors = st.multiselect("Sectors", list(SECTORS), default=list(SECTORS))
    per_sector = st.slider("Stocks per sector", 3, 10, 5)
    st.subheader("Filters")
    min_to = st.number_input("Min 20-day avg turnover (₹ crore)", 0.0, 500.0, 10.0, 5.0)
    above200 = st.checkbox("Require price above EMA200", True)
    max_rsi = st.slider("Max RSI (avoid overbought)", 60, 90, 78)
    use_f = st.checkbox("Use fundamentals", True)
    use_ai = st.checkbox("Use AI model", True)
    ai_w = st.slider("AI weight in final score", 0.0, 0.6, 0.30, 0.05, disabled=not use_ai)
    refresh = st.checkbox("Force fresh download (ignore today's cache)", False)
    go_btn = st.button("▶ Run report", type="primary", use_container_width=True)

if go_btn:
    bar = st.progress(0.0, "Starting…")
    s = Settings(mode=mode, exchange=exchange, sectors=sectors, per_sector=per_sector,
                 min_turnover_cr=min_to, require_above_ema200=above200, max_rsi=max_rsi,
                 use_fundamentals=use_f, use_ai=use_ai, ai_weight=ai_w, refresh=refresh)
    st.session_state["res"] = run(s, progress=lambda m, f: bar.progress(f, m))
    bar.empty()

res = st.session_state.get("res")
if not res:
    st.info("Choose settings in the sidebar and press **Run report**. First run takes 1–3 minutes "
            "(downloads ~180 stocks); re-runs the same day use the cache.")
    st.stop()

reg, picks, cfg = res["regime"], res["picks"], MODES[res["settings"].mode]

# ---------------- Header metrics
c = st.columns(5)
c[0].metric("NIFTY 50", f"{reg['close']:,}", reg["state"])
c[1].metric("NIFTY RSI", reg["rsi"])
c[2].metric("Data as of", reg["asof"])
c[3].metric("Eligible picks", f"{int(picks.Eligible.sum())} / {len(picks)}")
if res["ai"]:
    c[4].metric("AI out-of-sample AUC", res["ai"]["oos_auc"],
                f"top-10% win {res['ai']['top_decile_win_rate']*100:.0f}% vs base "
                f"{res['ai']['base_win_rate']*100:.0f}%")
if reg["state"] != "Bullish":
    st.warning(f"Market regime is **{reg['state']}** — reduce position size and prefer the "
               "highest-score, eligible setups only.")
if res["missing"]:
    with st.expander(f"{len(res['missing'])} symbols had no data (delisted/renamed) — edit universe.py"):
        st.write(", ".join(res["missing"]))

tab_picks, tab_sector, tab_all, tab_method = st.tabs(
    ["🎯 Top picks", "🏭 Sector strength", "📋 Full universe", "ℹ Method"])

PLAN_COLS = ["Ticker", "Name", "Close", "Score", "AI_Prob", "Setup", "Entry", "StopLoss",
             "Target1", "Target2", "RiskPct", "RR_T2", "TimeExit", "RSI", "ADX", "VolRatio",
             "RS_vs_Nifty%", "PE", "ROE%", "Flags"]


def chart(ticker, row):
    return trade_chart(res["frames"][ticker], row)


with tab_picks:
    for sec in [s for s in res["sectors"].index if s in set(picks.Sector)]:
        sp = picks[picks.Sector == sec]
        st.subheader(f"{sec}  ·  avg score {res['sectors'].loc[sec, 'AvgScore']}")
        st.dataframe(sp[PLAN_COLS], hide_index=True, use_container_width=True,
                     column_config={"Score": st.column_config.ProgressColumn(min_value=0, max_value=100),
                                    "AI_Prob": st.column_config.NumberColumn("AI win %")})
        for _, r in sp.iterrows():
            with st.expander(f"{r.Ticker} — {r.Setup} · score {r.Score}"
                             + (f" · ⚠ {r.Flags}" if r.Flags else "")):
                a, b = st.columns([1, 2])
                a.markdown(f"**Entry:** {r.EntryNote}  \n**Stop-loss:** {r.StopLoss} "
                           f"({r.RiskPct}% risk)  \n**Target 1:** {r.Target1}  \n**Target 2:** "
                           f"{r.Target2} (R:R {r.RR_T2})  \n**Next resistance:** {r.Resistance}  \n"
                           f"**Exit rule:** {r.ExitRule}  \n**Time exit / review by:** {r.TimeExit}")
                a.markdown("**Score breakdown:** " + " · ".join(
                    f"{k} {r[k]}" for k in ["Trend", "Momentum", "Volume", "Setup", "RelStrength",
                                            "Fundamental"]))
                a.markdown("**Why it qualified:**\n" + "\n".join(f"- {w}" for w in r.Why.split("; ") if w))
                b.plotly_chart(chart(r.Ticker, r), use_container_width=True)

with tab_sector:
    st.dataframe(res["sectors"], use_container_width=True)
    st.bar_chart(res["sectors"]["AvgScore"])

with tab_all:
    st.dataframe(res["all"].drop(columns=["Why", "EntryNote", "ExitRule"]),
                 hide_index=True, use_container_width=True)

with tab_method:
    st.markdown(f"""
**Mode: {res['settings'].mode}** — horizon {cfg['horizon']} trading days, stop = {cfg['stop_mult']}×ATR
(or just under swing support), T1 = {cfg['t1_r']}R, T2 = {cfg['t2_r']}R.

| Block | Max | What it checks |
|---|---|---|
| Trend | 25 | Price>EMA21>EMA50, EMA50>EMA200, EMA200 rising, Supertrend(10,3), weekly EMA10>EMA30 |
| Momentum | 20 | RSI 50–68 sweet spot, MACD histogram rising, ADX≥20 with +DI>−DI, Stoch-RSI turning up |
| Volume | 15 | Volume surge ≥1.5× 20-day avg on up day, OBV above EMA, up-day volume share, MFI 50–80 |
| Setup | 10 | Bullish liquidity sweep, Bollinger squeeze breakout, near 52-week high, pullback to EMA21 |
| Rel. strength | 10 | 3-month & 1-month return vs NIFTY 50 |
| Fundamentals | 20 | ROE, Debt/Equity, revenue growth, EPS growth, sane P/E |
| **AI** | weight {res['settings'].ai_weight:.0%} | Gradient-boosting model trained on the universe's own 3-year history to predict whether price hits {cfg['label_target']}×ATR before {cfg['stop_mult']}×ATR stop within {cfg['horizon']} days |

**AI validation:** {res['ai'] or 'disabled'}

**Hard filters (Eligible = no flags):** liquidity ≥ ₹{res['settings'].min_turnover_cr} cr/day,
price above EMA200 (optional), RSI ≤ {res['settings'].max_rsi}, not in a downtrend.

Data: Yahoo Finance end-of-day (delayed, adjusted). Fundamentals can be missing/stale for some names.
""")

# ---------------- Export
buf = io.BytesIO()
with __import__("pandas").ExcelWriter(buf, engine="openpyxl") as xw:
    picks.to_excel(xw, sheet_name="Top picks", index=False)
    res["sectors"].to_excel(xw, sheet_name="Sectors")
    res["all"].to_excel(xw, sheet_name="All stocks", index=False)
st.sidebar.download_button("⬇ Download Excel report", buf.getvalue(),
                           f"swing_{res['settings'].mode.lower()}_{date.today()}.xlsx",
                           use_container_width=True)
