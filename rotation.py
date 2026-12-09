"""Sector rotation (Relative Rotation Graph style) and market breadth.

Each sector index = equal-weight average of its stocks' daily returns. Weekly, versus NIFTY:
  RS-Ratio    = 100 + z-score of (sector / NIFTY) over 14 weeks       → right of 100 = outperforming
  RS-Momentum = 100 + z-score of the week-on-week change of RS-Ratio  → above 100 = improving
Quadrants: Leading (top-right) → Weakening (bottom-right) → Lagging (bottom-left) → Improving (top-left).
Sectors usually rotate clockwise. This is an approximation of the JdK RRG (the exact formula is proprietary).
"""
import numpy as np
import pandas as pd

from theme import SECTOR_STYLE, sc
from universe import SECTORS, to_ticker

QUAD = {(True, True): "Leading", (True, False): "Weakening", (False, False): "Lagging", (False, True): "Improving"}


def _z(s: pd.Series, n: int = 14) -> pd.Series:
    return (s - s.rolling(n).mean()) / s.rolling(n).std()


def sector_rrg(daily: dict, nifty: pd.DataFrame, tail: int = 5) -> pd.DataFrame:
    """Long frame: Sector, Week, RSR, RSM, Quadrant (last `tail` weeks)."""
    out = []
    bench = nifty.Close.resample("W-FRI").last()
    for sec, names in SECTORS.items():
        rets = pd.DataFrame({t: daily[t].Close.pct_change() for t in map(to_ticker, names) if t in daily})
        if rets.empty:
            continue
        idx = (1 + rets.mean(axis=1).fillna(0)).cumprod().resample("W-FRI").last()
        rs = idx / bench.reindex(idx.index).ffill()
        rsr = 100 + _z(rs)
        rsm = 100 + _z(rsr.diff())
        f = pd.DataFrame({"RSR": rsr, "RSM": rsm}).dropna().tail(tail)
        f["Sector"] = sec
        out.append(f.rename_axis("Week").reset_index())
    r = pd.concat(out, ignore_index=True)
    r["Quadrant"] = [QUAD[(x >= 100, y >= 100)] for x, y in zip(r.RSR, r.RSM)]
    return r


def latest(rrg: pd.DataFrame) -> pd.DataFrame:
    return rrg.sort_values("Week").groupby("Sector").tail(1).set_index("Sector")


def rrg_figure(rrg: pd.DataFrame):
    import plotly.graph_objects as go
    fig = go.Figure()
    lim = max(3.0, float(np.nanmax(np.abs(rrg[["RSR", "RSM"]].values - 100))) + 0.4)
    for (x0, x1, y0, y1, col, lab, ax, ay) in [
            (100, 100 + lim, 100, 100 + lim, "rgba(22,163,74,.10)", "Leading", 1, 1),
            (100, 100 + lim, 100 - lim, 100, "rgba(217,119,6,.10)", "Weakening", 1, -1),
            (100 - lim, 100, 100 - lim, 100, "rgba(220,38,38,.10)", "Lagging", -1, -1),
            (100 - lim, 100, 100, 100 + lim, "rgba(37,99,235,.10)", "Improving", -1, 1)]:
        fig.add_shape(type="rect", x0=x0, x1=x1, y0=y0, y1=y1, fillcolor=col, line_width=0, layer="below")
        fig.add_annotation(x=100 + ax * lim * 0.82, y=100 + ay * lim * 0.92, text=f"<b>{lab}</b>", showarrow=False,
                           font=dict(size=13, color="#64748b"))
    for sec, g in rrg.sort_values("Week").groupby("Sector"):
        col = sc(sec)
        icon = SECTOR_STYLE.get(sec, ("", ""))[1]
        fig.add_scatter(x=g.RSR, y=g.RSM, mode="lines+markers", line=dict(color=col, width=1.6), opacity=0.85,
                        marker=dict(size=[4] * (len(g) - 1) + [14], color=col, line=dict(color="white", width=1)), name=f"{icon} {sec}",
                        hovertemplate=f"{sec}<br>%{{customdata}}<br>RS-Ratio %{{x:.2f}}<br>RS-Momentum %{{y:.2f}}<extra></extra>",
                        customdata=g.Week.dt.strftime("%d %b"))
        last = g.iloc[-1]
        fig.add_annotation(x=last.RSR, y=last.RSM, text=icon, showarrow=False, yshift=16, font=dict(size=16))
    fig.update_layout(height=540, margin=dict(l=50, r=10, t=10, b=110), template="plotly_white",
                      xaxis=dict(title="RS-Ratio (strength vs NIFTY) →", range=[100 - lim, 100 + lim], zeroline=False),
                      yaxis=dict(title="RS-Momentum →", range=[100 - lim, 100 + lim], zeroline=False),
                      legend=dict(orientation="h", y=-0.2, font=dict(size=11)))
    return fig


def breadth_now(daily: dict) -> dict:
    """% of the list above 50/200-day averages and 52-week new highs vs new lows (latest day)."""
    a50 = a200 = hi = lo = n = 0
    for df in daily.values():
        c = df.Close
        if len(c) < 252:
            continue
        n += 1
        a50 += c.iloc[-1] > c.tail(50).mean()
        a200 += c.iloc[-1] > c.tail(200).mean()
        hi += df.High.iloc[-1] >= df.High.tail(252).max()
        lo += df.Low.iloc[-1] <= df.Low.tail(252).min()
    return dict(above50=round(a50 / n * 100, 1), above200=round(a200 / n * 100, 1), new_highs=int(hi),
                new_lows=int(lo), stocks=n) if n else {}
