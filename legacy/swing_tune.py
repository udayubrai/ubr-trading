"""Expanding walk-forward tuning for the daily swing setups (10 years of data).

For every setup × holding horizon (days / weeks / months) the grid is
  market filter (none / NIFTY uptrend / breadth / India VIX / all three) × stop (1.5 / 2 / 3 ATR)
  × exit (2R / 3R / ATR trail / EMA21 / EMA5).
Breadth / VIX / combined filters were tested and made results WORSE out-of-sample (more choices → more
overfitting: avg +0.123R vs +0.154R per trade over 54 strategies, Dec 2026), so live settings choose only from
LIVE_FILTERS; the all-filter result is still reported as AllFiltersR for transparency.
For each test year Y (2019 → now) the best grid point is chosen using ONLY years before Y, then its
result in year Y is recorded. Those out-of-sample years are combined to judge the strategy:
  validated = OOS avg net R ≥ 0.05, profit factor ≥ 1.10, ≥ 50 OOS trades, positive in ≥ 60% of test years.
Live parameters are then chosen on all years (what you trade from today).

    python swing_tune.py            # ~2-4 minutes, writes swing_params.json
"""
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from data import get_prices
from swing_engine import FILTERS, HOLDS, events, market_context, prepare, setups, simulate
from universe import BENCHMARK, SECTORS, to_ticker

ROOT = Path(__file__).parent
OUT = ROOT / "swing_params.json"
PERIOD = "10y"
VIX_TICKER = "^INDIAVIX"
FIRST_TEST_YEAR = 2019
LIVE_FILTERS = ["any", "nifty"]
MIN_TRAIN, MIN_OOS, MIN_OOS_R, MIN_OOS_PF, MIN_POS_FOLDS = 60, 50, 0.05, 1.10, 0.6
KEYS = ["Setup", "Hold", "Mkt", "StopATR", "Exit"]
SUMS = ["n", "sR", "sG", "sW", "sL", "wins", "sD", "sRet"]


def load(refresh=False, period=PERIOD):
    tickers = [to_ticker(s) for sec in SECTORS.values() for s in sec]
    daily = get_prices(tickers + [BENCHMARK], period=period, refresh=refresh)
    nifty = daily.pop(BENCHMARK)
    return daily, nifty


def context(daily, nifty, refresh=False, period=PERIOD):
    """Breadth + India VIX per day (see swing_engine.market_context)."""
    try:
        vix = get_prices([VIX_TICKER], period=period, refresh=refresh).get(VIX_TICKER)
    except Exception:
        vix = None
    return market_context(daily, nifty, vix)


def yearly_sums(res: pd.DataFrame) -> pd.DataFrame:
    res = res.assign(Year=pd.DatetimeIndex(res.Date).year, W=res.NetR.where(res.NetR > 0, 0),
                     Lo=(-res.NetR).where(res.NetR <= 0, 0), Win=(res.NetR > 0).astype(int))
    x = pd.concat([res[res[f"F_{f}"]].assign(Mkt=f) for f in FILTERS])
    return x.groupby(KEYS + ["Year"]).agg(n=("NetR", "size"), sR=("NetR", "sum"), sG=("GrossR", "sum"),
                                          sW=("W", "sum"), sL=("Lo", "sum"), wins=("Win", "sum"),
                                          sD=("Days", "sum"), sRet=("RetPct", "sum"))


def stats(s: pd.Series) -> dict:
    n = s.n
    if not n:
        return dict(n=0, avgR=None, win=None, pf=None, days=None, ret=None, gross=None)
    return dict(n=int(n), avgR=round(s.sR / n, 3), win=round(s.wins / n * 100, 1),
                pf=round(s.sW / s.sL, 2) if s.sL > 0 else None, days=round(s.sD / n, 1),
                ret=round(s.sRet / n, 2), gross=round(s.sG / n, 3))


def best_combo(train: pd.DataFrame):
    """train: rows indexed by (Mkt, StopATR, Exit) with summed columns. Returns best index or None."""
    t = train[train.n >= MIN_TRAIN]
    if t.empty:
        return None, 0.0
    avg = t.sR / t.n
    return avg.idxmax(), float((avg > 0).mean())


def walk_forward(g: pd.DataFrame, test_years: list[int]):
    """Expanding walk-forward: each test year uses the grid point that was best on earlier years only."""
    oos, folds = pd.Series(0.0, index=SUMS), []
    for y in test_years:
        tr = g[g.index.get_level_values("Year") < y].groupby(level=["Mkt", "StopATR", "Exit"]).sum()
        combo, _ = best_combo(tr)
        if combo is None:
            continue
        te = g[g.index.get_level_values("Year") == y].droplevel("Year")
        if combo in te.index:
            s = te.loc[combo]
            oos += s[SUMS]
            folds.append(dict(year=int(y), combo=list(map(str, combo)), n=int(s.n), avgR=round(s.sR / s.n, 3),
                              trainR=round(float((tr.sR / tr.n).loc[combo]), 3)))
    return oos, folds


def main():
    daily, nifty = load()
    ctx = context(daily, nifty)
    first, last = nifty.index[0].date(), nifty.index[-1].date()
    print(f"{len(daily)} stocks · {first} → {last}")
    agg = []
    for n, (t, df) in enumerate(daily.items(), 1):
        d = prepare(df, nifty, ctx)
        ev = events(t, d)
        if len(ev):
            res = simulate(ev, d)
            if len(res):
                agg.append(yearly_sums(res))
        if n % 30 == 0:
            print(f"  {n}/{len(daily)} stocks simulated")
    Y = pd.concat(agg).groupby(level=list(range(len(KEYS) + 1))).sum()
    Y.reset_index().to_csv(ROOT / "reports" / "swing_tuning_yearly.csv", index=False)
    years = sorted(Y.index.get_level_values("Year").unique())
    test_years = [y for y in years if y >= FIRST_TEST_YEAR]

    rules = {name: r for name, (_, _, r) in setups(prepare(next(iter(daily.values())), nifty, ctx)).items()}
    result, rows = {}, []
    for (setup, hold), g in Y.groupby(level=["Setup", "Hold"]):
        g_all = g.droplevel(["Setup", "Hold"])
        g = g_all[g_all.index.get_level_values("Mkt").isin(LIVE_FILTERS)]
        oos, folds = walk_forward(g, test_years)
        alt_oos, _ = walk_forward(g_all, test_years)
        allyrs = g.groupby(level=["Mkt", "StopATR", "Exit"]).sum()
        combo, robust = best_combo(allyrs)
        if combo is None:
            continue
        mkt, k, ex = combo
        o = stats(oos)
        pos_share = np.mean([f["avgR"] > 0 for f in folds]) if folds else 0.0
        validated = bool(o["n"] >= MIN_OOS and (o["avgR"] or -1) >= MIN_OOS_R and (o["pf"] or 0) >= MIN_OOS_PF
                         and pos_share >= MIN_POS_FOLDS)
        sid = f"{setup} | {HOLDS[hold].split(' ')[0]}"
        result[sid] = dict(params=dict(setup=setup, hold=int(hold), filter=str(mkt), market_filter=mkt != "any",
                                                  stop_atr=float(k), exit=ex),
                           rule=rules[setup], validated=validated, robust_share=round(robust, 2),
                           positive_years=round(float(pos_share), 2), folds=folds,
                           train=stats(allyrs.loc[combo]), test=o, test_all_filters=stats(alt_oos))
        rows.append(dict(Strategy=sid, Mkt=mkt, Stop=k, Exit=ex, OOS_N=o["n"], OOS_R=o["avgR"], OOS_Win=o["win"],
                         OOS_PF=o["pf"], AvgDays=o["days"], PosYears=f"{sum(f['avgR'] > 0 for f in folds)}/{len(folds)}",
                         AllFiltersR=stats(alt_oos)["avgR"], InSampleR=stats(allyrs.loc[combo])["avgR"], Robust=round(robust, 2), Validated=validated))

    OUT.write_text(json.dumps(dict(
        generated=datetime.now().isoformat(timespec="minutes"), method="expanding walk-forward",
        train=[str(first), "each test year uses only earlier years"], test=[str(test_years[0]), str(test_years[-1])],
        live_filters=LIVE_FILTERS,
        rules=dict(min_test=MIN_OOS, min_test_avgR=MIN_OOS_R, min_test_pf=MIN_OOS_PF, min_positive_years=MIN_POS_FOLDS),
        strategies=result), indent=2, default=float))
    rep = pd.DataFrame(rows).sort_values("OOS_R", ascending=False)
    pd.set_option("display.width", 230)
    print(rep.to_string(index=False))
    print(f"\nValidated: {int(rep.Validated.sum())} / {len(rep)} → {OUT.name}")


if __name__ == "__main__":
    main()
