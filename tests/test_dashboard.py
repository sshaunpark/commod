"""Seasonality preserves reporting dates, missing weeks, and year selections."""

import pandas as pd

from dash_app.analysis.storage import DEFAULT_SERIES, seasonal_history
from dash_app.charts.storage import seasonality_figure


def observations(dates, values):
    return pd.DataFrame({
        "series": DEFAULT_SERIES,
        "week_ending_date": pd.to_datetime(dates),
        "value": values,
    })


def test_missing_week_stays_a_gap_and_latest_year_stops_at_last_report():
    data = observations(["2026-01-02", "2026-01-16"], [100, 120])
    history = seasonal_history(data, DEFAULT_SERIES, [2026])

    assert history["week_ending_date"].tolist() == list(pd.to_datetime([
        "2026-01-02", "2026-01-09", "2026-01-16",
    ]))
    assert pd.isna(history.iloc[1]["value"])
    assert history.iloc[-1]["plot_date"] == pd.Timestamp("2000-01-16")
    assert not seasonality_figure(data, DEFAULT_SERIES, [2026]).data[0].connectgaps


def test_february_29_retains_its_month_day_and_reported_value():
    data = observations(["2036-02-29"], [150])  # A Friday in a leap year.
    history = seasonal_history(data, DEFAULT_SERIES, [2036])
    reported = history.loc[history["value"].notna()].iloc[0]

    assert reported["week_ending_date"] == pd.Timestamp("2036-02-29")
    assert reported["plot_date"] == pd.Timestamp("2000-02-29")
    assert reported["value"] == 150


def test_only_selected_years_are_plotted_and_hover_keeps_original_dates():
    data = observations(["2024-01-05", "2025-01-03", "2026-01-02"], [100, 110, 120])
    figure = seasonality_figure(data, DEFAULT_SERIES, [2025, 2026])

    assert [trace.name for trace in figure.data] == ["2025", "2026"]
    assert figure.data[-1].customdata[0] == "02 Jan 2026"
    assert figure.data[-1].line.width > figure.data[0].line.width
    empty = seasonality_figure(data, DEFAULT_SERIES, [])
    assert len(empty.data) == 0
    assert "Choose at least one year" in empty.layout.annotations[0].text
