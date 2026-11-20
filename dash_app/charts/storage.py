"""The dashboard's single seasonality chart."""

import pandas as pd
import plotly.graph_objects as go

from dash_app.analysis.storage import DISPLAY_YEAR, seasonal_history


_COLORS = ["#0f766e", "#c27615", "#8b5fc2", "#64748b", "#bd526a", "#478299"]


def empty_figure(message: str) -> go.Figure:
    figure = go.Figure()
    figure.update_layout(
        template="plotly_white", paper_bgcolor="white", plot_bgcolor="white",
        font={"family": "Arial, sans-serif", "size": 14, "color": "#203047"},
        margin={"l": 80, "r": 25, "t": 25, "b": 85},
        hovermode="closest",
        legend={"orientation": "h", "x": 0.5, "xanchor": "center", "y": -0.14, "yanchor": "top"},
    )
    figure.update_xaxes(
        type="date", range=[f"{DISPLAY_YEAR}-01-01", f"{DISPLAY_YEAR}-12-31"],
        tick0=f"{DISPLAY_YEAR}-01-01", dtick="M1", tickformat="%b",
        showgrid=False, zeroline=False, fixedrange=False,
    )
    figure.update_yaxes(
        title_text="Billion cubic feet (Bcf)", tickformat=",.0f", rangemode="tozero",
        gridcolor="#edf1f5", zerolinecolor="#dbe3ed",
    )
    if message:
        figure.add_annotation(
            text=message, x=0.5, y=0.5, xref="paper", yref="paper",
            showarrow=False, font={"size": 16, "color": "#63758a"},
        )
    return figure


def seasonality_figure(data: pd.DataFrame, series: str, years: list[int] | None) -> go.Figure:
    if not years:
        return empty_figure("Choose at least one year to display.")
    history = seasonal_history(data, series, years)
    if history.empty or not history["value"].notna().any():
        return empty_figure("No observations are available for this selection.")
    latest_year = pd.to_datetime(data.loc[data["series"].eq(series), "week_ending_date"]).dt.year.max()
    figure = empty_figure("")
    for year, rows in history.groupby("year", sort=True):
        latest = year == latest_year
        figure.add_trace(go.Scatter(
            x=rows["plot_date"], y=rows["value"], name=str(year), mode="lines",
            line={"color": "#000000" if latest else _COLORS[int(year) % len(_COLORS)],
                  "width": 3.3 if latest else 1.8},
            opacity=1 if latest else 0.8, connectgaps=False,
            customdata=rows["week_ending_date"].dt.strftime("%d %b %Y"),
            hovertemplate="<b>%{customdata}</b><br>%{y:,.0f} Bcf<extra>%{fullData.name}</extra>",
        ))
    return figure
