"""Shared price chart: candles + EMAs + trade levels, volume, RSI."""
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def trade_chart(d, row, bars: int = 160, dark: bool = False) -> go.Figure:
    d = d.tail(bars)
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.6, 0.18, 0.22],
                        vertical_spacing=0.03)
    fig.add_candlestick(x=d.index, open=d.Open, high=d.High, low=d.Low, close=d.Close,
                        name="Price", row=1, col=1)
    for n, col in [(21, "#f59e0b"), (50, "#3b82f6"), (200, "#a855f7")]:
        fig.add_scatter(x=d.index, y=d[f"EMA{n}"], name=f"EMA{n}",
                        line=dict(width=1.3, color=col), row=1, col=1)
    for lvl, nm, col in [(row["Entry"], "Entry", "#2563eb"), (row["StopLoss"], "Stop", "#dc2626"),
                         (row["Target1"], "T1", "#16a34a"), (row["Target2"], "T2", "#15803d")]:
        fig.add_hline(y=lvl, line_dash="dash", line_color=col, annotation_text=f"{nm} {lvl}",
                      annotation_position="right", row=1, col=1)
    sweep = d[d["SweepBull"] & ~d["SweepBull"].shift(1, fill_value=False)]
    if len(sweep):
        fig.add_scatter(x=sweep.index, y=sweep.Low * 0.99, mode="markers", name="Liquidity sweep",
                        marker=dict(symbol="triangle-up", size=10, color="#16a34a"), row=1, col=1)
    fig.add_bar(x=d.index, y=d.Volume, name="Volume", marker_color="#94a3b8", row=2, col=1)
    fig.add_scatter(x=d.index, y=d.VolSMA20, name="Vol SMA20", line=dict(color="#64748b", width=1),
                    row=2, col=1)
    fig.add_scatter(x=d.index, y=d.RSI, name="RSI", line=dict(color="#0ea5e9"), row=3, col=1)
    for y in (30, 50, 70):
        fig.add_hline(y=y, line_dash="dot", line_color="#94a3b8", row=3, col=1)
    fig.update_layout(height=600, xaxis_rangeslider_visible=False, margin=dict(t=10, b=10, l=10, r=70),
                      legend=dict(orientation="h", y=1.04), template="plotly_dark" if dark else "plotly_white")
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    return fig
