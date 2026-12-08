"""Walk-forward tuning of the intraday setups.

For every setup it tries a small grid of entry filters × exit rules, picks the best on the
first 60% of sessions (TRAIN) and then reports the untouched last 40% (TEST).
A setup is marked validated only if TEST is profitable after costs with enough trades.
Results go to tuned_params.json, which day_report.py uses automatically.

    python tune.py
"""
import itertools
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from data import get_prices
from intraday import IST, events, get_intraday, prepare, select, simulate
from universe import BENCHMARK, SECTORS, to_ticker

# window × direction filter (none / stock's daily trend / NIFTY's daily trend) × min RVOL
FILTERS = [(w, al == "stock", rv, al == "market")
           for w, al, rv in itertools.product(["all", "morning"], ["none", "stock", "market"], [0.0, 1.5])]
EXITS = list(itertools.product([1.0, 1.5, 2.0], ["levels", "2R", "3R", "EOD"]))   # stop ATR, target
TRAIN_FRAC, MIN_TRAIN, MIN_TEST, MIN_TEST_R = 0.6, 40, 25, 0.03
OUT = Path(__file__).parent / "tuned_params.json"


def stats(g):
    r = g.NetR
    loss = -r[r <= 0].sum()
    return pd.Series({"n": len(r), "avgR": r.mean(), "win": (r > 0).mean() * 100,
                      "pf": r[r > 0].sum() / loss if loss > 0 else np.nan, "gross": g.GrossR.mean()})


def main(min_turnover=50.0):
    tickers = [to_ticker(s) for sec in SECTORS.values() for s in sec]
    daily = get_prices(tickers + [BENCHMARK])
    nifty = daily.pop(BENCHMARK)
    liquid = [t for t, df in daily.items() if (df.Close * df.Volume).tail(20).mean() / 1e7 >= min_turnover]
    intra = get_intraday(liquid)
    print(f"Preparing {len(intra)} stocks…")
    prepared = {t: prepare(df, daily.get(t), nifty) for t, df in intra.items()}
    evs = {t: events(t, d) for t, d in prepared.items()}

    sessions = sorted({x for d in prepared.values() for x in d.date.unique()})
    cut = sessions[int(len(sessions) * TRAIN_FRAC)]
    print(f"{len(sessions)} sessions · TRAIN {sessions[0]} → {sessions[int(len(sessions)*TRAIN_FRAC)-1]} · "
          f"TEST {cut} → {sessions[-1]}")

    rows = []
    for fi, (w, tr, rv, mk) in enumerate(FILTERS):
        print(f"  filter {fi + 1}/{len(FILTERS)}: window={w} stock-trend={tr} nifty-trend={mk} rvol≥{rv}")
        for t, ev in evs.items():
            if ev.empty:
                continue
            sel = select(ev, w, tr, rv, mk)
            if sel.empty:
                continue
            res = simulate(sel, prepared[t], EXITS)
            if res.empty:
                continue
            res = res.dropna(subset=["NetR"])
            res["window"], res["trend"], res["rvol"], res["market"] = w, tr, rv, mk
            rows.append(res[["Setup", "Date", "NetR", "GrossR", "StopATR", "TargetRule", "window", "trend", "rvol",
                             "market"]])
    allr = pd.concat(rows, ignore_index=True)
    allr["Split"] = np.where(allr.Date < cut, "train", "test")
    keys = ["Setup", "window", "trend", "market", "rvol", "StopATR", "TargetRule"]
    grid = allr.groupby(keys + ["Split"])[["NetR", "GrossR"]].apply(stats).unstack("Split")
    grid.columns = [f"{b}_{a}" for a, b in grid.columns]

    result, report = {}, []
    for setup, g in grid.groupby(level="Setup"):
        g = g[g.train_n >= MIN_TRAIN]
        if g.empty:
            continue
        best = g.sort_values("train_avgR", ascending=False).iloc[0]
        key = dict(zip(keys, best.name))
        # robustness: share of the grid that is profitable on TRAIN for this setup
        robust = float((g.train_avgR > 0).mean())
        validated = bool(best.train_avgR > 0 and best.test_n >= MIN_TEST and best.test_avgR >= MIN_TEST_R)
        params = dict(window=key["window"], trend=bool(key["trend"]), market=bool(key["market"]),
                      rvol=float(key["rvol"]),
                      stop_atr=float(key["StopATR"]), target=key["TargetRule"])
        result[setup] = dict(params=params, validated=validated, robust_share=round(robust, 2),
                             train=dict(n=int(best.train_n), avgR=round(best.train_avgR, 3),
                                        win=round(best.train_win, 1), pf=round(best.train_pf, 2)),
                             test=dict(n=int(np.nan_to_num(best.test_n)), avgR=round(best.test_avgR, 3),
                                       win=round(best.test_win, 1), pf=round(best.test_pf, 2),
                                       gross=round(best.test_gross, 3)))
        report.append(dict(Setup=setup, **params, TrainN=int(best.train_n), TrainR=round(best.train_avgR, 3),
                           TestN=int(np.nan_to_num(best.test_n)), TestR=round(best.test_avgR, 3),
                           TestWin=round(best.test_win, 1), TestPF=round(best.test_pf, 2),
                           Robust=round(robust, 2), Validated=validated))

    OUT.write_text(json.dumps(dict(generated=datetime.now(IST).isoformat(timespec="minutes"),
                                   train=[str(sessions[0]), str(sessions[int(len(sessions)*TRAIN_FRAC)-1])],
                                   test=[str(cut), str(sessions[-1])], rules=dict(
                                       min_train=MIN_TRAIN, min_test=MIN_TEST, min_test_avgR=MIN_TEST_R),
                                   setups=result), indent=2))
    grid.reset_index().to_csv(Path(__file__).parent / "reports" / "tuning_grid.csv", index=False)
    rep = pd.DataFrame(report).sort_values("TestR", ascending=False)
    pd.set_option("display.width", 220)
    print(rep.to_string(index=False))
    print(f"\nValidated: {int(rep.Validated.sum())} / {len(rep)} → {OUT.name}")


if __name__ == "__main__":
    main()
