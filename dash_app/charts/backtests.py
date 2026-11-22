"""Plot completed dummy strategies, highlighting the highest total return."""

import pandas as pd
import plotly.graph_objects as go


def strategy_returns_figure(history=None, run_id=None, message="Waiting for completed strategies."):
    history = pd.DataFrame() if history is None else history
    figure = go.Figure()
    figure.update_layout(
        template="plotly_white", paper_bgcolor="white", plot_bgcolor="white",
        font={"family": "Arial, sans-serif", "size": 14, "color": "#203047"},
        margin={"l": 80, "r": 25, "t": 25, "b": 85}, hovermode="closest",
        legend={"orientation": "h", "x": 0, "y": -0.16, "yanchor": "top"},
        uirevision=run_id,
    )
    figure.update_xaxes(title_text="Trade date", showgrid=False)
    figure.update_yaxes(
        title_text="Cumulative return", tickformat=".1%",
        gridcolor="#edf1f5", zerolinecolor="#dbe3ed",
    )
    if history.empty:
        figure.add_annotation(
            text=message, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False,
            font={"size": 16, "color": "#63758a"},
        )
        return figure

    best = history.iloc[-1].idxmax()
    others = [strategy for strategy in history if strategy != best]
    for index, strategy in enumerate(others):
        figure.add_trace(go.Scattergl(
            x=history.index, y=history[strategy], mode="lines", meta=strategy,
            name=f"Other dummy strategies ({len(others)})", legendgroup="others", showlegend=index == 0,
            line={"color": "#9ca3af", "width": 0.8}, opacity=0.5, connectgaps=False,
            hovertemplate="<b>%{meta}</b><br>%{x|%d %b %Y}<br>%{y:.2%}<extra></extra>",
        ))
    figure.add_trace(go.Scattergl(
        x=history.index, y=history[best], mode="lines", name=f"{best} · best completed",
        line={"color": "#2563eb", "width": 3}, connectgaps=False,
        hovertemplate="<b>%{fullData.name}</b><br>%{x|%d %b %Y}<br>%{y:.2%}<extra></extra>",
    ))
    return figure
