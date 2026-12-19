"""AI layer: a gradient-boosted model trained on the universe's own price history.

Label (triple-barrier, matches how the trade plan is managed):
    1 if price touches  close + target_mult*ATR  BEFORE  close - stop_mult*ATR
    within `horizon` trading days, else 0.
The model outputs P(win) for the latest bar of every stock. It is validated on a
walk-forward split (train on older dates, test on the most recent 20% of dates)
and the out-of-sample AUC / hit-rate is reported so you can judge how much to trust it.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

FEATURES = [
    "RSI", "StochRSI", "MACD_h_n", "ADX", "DI_diff", "d_EMA21", "d_EMA50", "d_EMA200",
    "EMA50_slope", "VolRatio", "BB_width", "Squeeze", "Ret5", "Ret20", "Ret60",
    "RS60", "OBV_trend", "MFI", "Supertrend", "SweepBull", "SweepBear", "d_High52",
]


def build_features(d: pd.DataFrame, bench_ret60: pd.Series) -> pd.DataFrame:
    f = pd.DataFrame(index=d.index)
    c, a = d["Close"], d["ATR"].replace(0, np.nan)
    f["RSI"], f["StochRSI"], f["ADX"], f["MFI"] = d["RSI"], d["StochRSI"], d["ADX"], d["MFI"]
    f["MACD_h_n"] = d["MACD_hist"] / a
    f["DI_diff"] = d["+DI"] - d["-DI"]
    for n in (21, 50, 200):
        f[f"d_EMA{n}"] = (c - d[f"EMA{n}"]) / a
    f["EMA50_slope"] = d["EMA50"].pct_change(10) * 100
    f["VolRatio"], f["BB_width"], f["Squeeze"] = d["VolRatio"], d["BB_width"], d["Squeeze"]
    f["Ret5"], f["Ret20"], f["Ret60"] = d["Ret5"], d["Ret20"], d["Ret60"]
    f["RS60"] = d["Ret60"] - bench_ret60.reindex(d.index).ffill()
    f["OBV_trend"] = (d["OBV"] > d["OBV_EMA"]).astype(int)
    f["Supertrend"] = d["Supertrend"]
    f["SweepBull"], f["SweepBear"] = d["SweepBull"].astype(int), d["SweepBear"].astype(int)
    f["d_High52"] = c / d["High52"] - 1
    return f


def triple_barrier(d: pd.DataFrame, horizon: int, target_mult: float, stop_mult: float) -> pd.Series:
    c, h, l, a = d["Close"].values, d["High"].values, d["Low"].values, d["ATR"].values
    n = len(d)
    y = np.full(n, np.nan)
    for i in range(n - horizon):
        tgt, stp = c[i] + target_mult * a[i], c[i] - stop_mult * a[i]
        y[i] = 0
        for j in range(i + 1, i + horizon + 1):
            if l[j] <= stp:
                break
            if h[j] >= tgt:
                y[i] = 1
                break
    return pd.Series(y, index=d.index)


class SwingAI:
    def __init__(self, horizon: int, target_mult: float, stop_mult: float):
        self.horizon, self.tm, self.sm = horizon, target_mult, stop_mult
        self.model = HistGradientBoostingClassifier(
            max_iter=300, learning_rate=0.05, max_depth=5, l2_regularization=1.0,
            min_samples_leaf=80, random_state=42)
        self.metrics = {}

    def fit_predict(self, frames: dict[str, pd.DataFrame], bench_ret60: pd.Series) -> pd.Series:
        rows, latest = [], {}
        for t, d in frames.items():
            f = build_features(d, bench_ret60)
            f["y"] = triple_barrier(d, self.horizon, self.tm, self.sm)
            f["ticker"] = t
            f = f.iloc[200:]  # warm-up for EMA200
            latest[t] = f[FEATURES].iloc[-1]
            rows.append(f.dropna(subset=["y"]))
        data = pd.concat(rows).replace([np.inf, -np.inf], np.nan)
        data = data.sort_index()

        dates = data.index.unique().sort_values()
        cut = dates[int(len(dates) * 0.8)]
        # embargo = horizon days so train labels don't leak into the test window
        embargo = dates[max(0, int(len(dates) * 0.8) - self.horizon)]
        train, test = data[data.index < embargo], data[data.index >= cut]

        self.model.fit(train[FEATURES], train["y"])
        p = self.model.predict_proba(test[FEATURES])[:, 1]
        top = test.assign(p=p).groupby(level=0, group_keys=False).apply(
            lambda g: g.nlargest(max(1, len(g) // 10), "p"))
        self.metrics = {
            "oos_auc": round(roc_auc_score(test["y"], p), 3) if test["y"].nunique() > 1 else np.nan,
            "base_win_rate": round(test["y"].mean(), 3),
            "top_decile_win_rate": round(top["y"].mean(), 3),
            "train_rows": len(train), "test_rows": len(test),
            "test_from": str(cut.date()),
        }
        # refit on everything for the live prediction
        self.model.fit(data[FEATURES], data["y"])
        X = pd.DataFrame(latest).T[FEATURES].astype(float).replace([np.inf, -np.inf], np.nan)
        return pd.Series(self.model.predict_proba(X)[:, 1], index=X.index)
