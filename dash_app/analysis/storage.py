"""Prepare reported storage observations for a calendar seasonality view."""

import pandas as pd


DEFAULT_SERIES = "NW2_EPG0_SWO_R48_BCF"
DISPLAY_YEAR = 2000  # A leap year preserves February 29 in historical observations.
_REGIONS = ["Lower 48", "East", "Midwest", "Mountain", "Pacific", "South Central"]


def series_label(region: str, storage_type: str) -> str:
    return region if storage_type == "all" else f"{region} · {storage_type.title()}"


def series_options(data: pd.DataFrame) -> list[dict]:
    series = data[["series", "region", "storage_type"]].drop_duplicates().copy()
    series["region_order"] = series["region"].map({name: index for index, name in enumerate(_REGIONS)})
    series["type_order"] = series["storage_type"].map({"all": 0, "salt": 1, "nonsalt": 2})
    series = series.sort_values(["region_order", "type_order"])
    return [
        {"label": series_label(row.region, row.storage_type), "value": row.series}
        for row in series.itertuples()
    ]


def available_years(data: pd.DataFrame) -> list[int]:
    return sorted(pd.to_datetime(data["week_ending_date"]).dt.year.unique().tolist())


def seasonal_history(data: pd.DataFrame, series: str, years: list[int]) -> pd.DataFrame:
    """Align month/day to a shared axis, retaining original dates and missing weeks.

    Each year ends at its last reported observation. Missing reporting weeks
    within that span become gaps; no values are interpolated or carried forward.
    """
    columns = ["week_ending_date", "plot_date", "year", "value"]
    selected = data.loc[data["series"].eq(series), ["week_ending_date", "value"]].copy()
    if selected.empty or not years:
        return pd.DataFrame(columns=columns)
    selected["week_ending_date"] = pd.to_datetime(selected["week_ending_date"])
    if selected["week_ending_date"].duplicated().any():
        raise ValueError("Storage observations contain duplicate reporting weeks.")
    histories = []
    for year in sorted(set(years)):
        reported = selected.loc[selected["week_ending_date"].dt.year.eq(year)]
        if reported.empty:
            continue
        weeks = pd.date_range(f"{year}-01-01", reported["week_ending_date"].max(), freq="W-FRI")
        history = reported.set_index("week_ending_date").reindex(weeks).rename_axis("week_ending_date").reset_index()
        history["plot_date"] = history["week_ending_date"].map(
            lambda week: pd.Timestamp(DISPLAY_YEAR, week.month, week.day)
        )
        history["year"] = year
        histories.append(history[columns])
    return pd.concat(histories, ignore_index=True) if histories else pd.DataFrame(columns=columns)
