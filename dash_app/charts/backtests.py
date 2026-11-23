"""Parameter heatmap and the selected dummy strategy's cumulative returns."""

import plotly.graph_objects as go

from dash_app.analysis.backtests import PARAMETERS, cumulative_returns, parameter_axes


SHARPE_COLORS = [[0, "#f08a87"], [0.5, "#fff7ed"], [1, "#69c695"]]


def _figure(run_id=None):
    figure = go.Figure()
    figure.update_layout(
        template="plotly_white", paper_bgcolor="white", plot_bgcolor="white",
        font={"family": "Arial, sans-serif", "size": 13, "color": "#203047"},
        margin={"l": 75, "r": 25, "t": 25, "b": 65},
        uirevision=run_id, hovermode="closest",
    )
    return figure


def strategy_sharpe_figure(records=(), run_id=None, selected=None):
    """Every pair of axis labels specifies all four parameters and one strategy."""
    figure = _figure(f"{run_id}:four-parameters")
    figure.update_layout(margin={"l": 130, "r": 25, "t": 25, "b": 125}, dragmode="zoom")
    figure.update_xaxes(
        title_text="Lookback | Drift shrinkage", type="category", showgrid=False,
        tickangle=-90, tickfont={"size": 9}, ticks="", automargin=True,
    )
    figure.update_yaxes(
        title_text="Risk penalty | Turnover penalty", type="category", showgrid=False,
        tickfont={"size": 9}, ticks="", zeroline=False, automargin=True,
    )
    if not records:
        figure.add_annotation(
            text="Waiting for completed dummy strategies. Select a run to begin.",
            x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False,
            font={"size": 15, "color": "#63758a"},
        )
        return figure

    x_pairs, y_pairs = parameter_axes(records)
    x = [f"{lookback:g} | {drift:g}" for lookback, drift in x_pairs]
    y = [f"{risk:g} | {turnover:g}" for risk, turnover in y_pairs]
    figure.update_xaxes(categoryorder="array", categoryarray=x, tickmode="array", tickvals=x, ticktext=x)
    figure.update_yaxes(categoryorder="array", categoryarray=y, tickmode="array", tickvals=y, ticktext=y)
    indexed = {tuple(row[name] for name in PARAMETERS): row for row in records}
    values, backgrounds, statuses, details = [], [], [], []
    for risk, turnover in y_pairs:
        value_row, background_row, status_row, detail_row = [], [], [], []
        for lookback, drift in x_pairs:
            record = indexed.get((lookback, risk, drift, turnover))
            value_row.append(record["sharpe"] if record else None)
            background_row.append(1 if record and record["sharpe"] is None else 0)
            if record:
                sharpe = "undefined" if record["sharpe"] is None else f"{record['sharpe']:.3f}"
                status_row.append(f"{record['strategy']} · Sharpe {sharpe}")
            else:
                status_row.append("No completed result for this configuration")
            detail_row.append([record["strategy"], lookback, drift, risk, turnover,
                               record["total_return"], record["observations"]] if record else None)
        values.append(value_row)
        backgrounds.append(background_row)
        statuses.append(status_row)
        details.append(detail_row)

    figure.add_trace(go.Heatmap(
        z=backgrounds, x=x, y=y, customdata=statuses, zmin=0, zmax=1,
        colorscale=[[0, "#edf1f5"], [1, "#9ca3af"]], showscale=False,
        xgap=1, ygap=1,
        hovertemplate="Lookback | Drift: %{x}<br>Risk | Turnover: %{y}<br>%{customdata}<extra></extra>",
    ))
    defined = [value for row in values for value in row if value is not None]
    if defined:
        low, high = min(defined), max(defined)
        if low == high:
            low, high = low - 1, high + 1
        figure.add_trace(go.Heatmap(
            z=values, x=x, y=y, customdata=details,
            colorscale=SHARPE_COLORS, zmin=low, zmax=high, xgap=1, ygap=1,
            colorbar={"title": {"text": "Sharpe"}, "thickness": 14, "len": 0.85},
            texttemplate="%{z:.2f}" if max(len(x), len(y)) <= 20 else None,
            textfont={"size": 11, "color": "#172b25"}, hoverongaps=False,
            hovertemplate="<b>%{customdata[0]}</b><br>Lookback: %{customdata[1]}"
                          "<br>Drift shrinkage: %{customdata[2]}<br>Risk penalty: %{customdata[3]}"
                          "<br>Turnover penalty: %{customdata[4]}<br><b>Sharpe: %{z:.3f}</b>"
                          "<br>Total return: %{customdata[5]:+.2%}"
                          "<br>Daily observations: %{customdata[6]:,}<extra></extra>",
        ))

    # Separate the outer parameter groups without combining any configurations.
    for column in range(1, len(x_pairs)):
        if x_pairs[column][0] != x_pairs[column - 1][0]:
            figure.add_shape(type="line", x0=column - 0.5, x1=column - 0.5, y0=0, y1=1,
                             xref="x", yref="paper", line={"color": "#b4c0cf", "width": 1})
    for row in range(1, len(y_pairs)):
        if y_pairs[row][0] != y_pairs[row - 1][0]:
            figure.add_shape(type="line", x0=0, x1=1, y0=row - 0.5, y1=row - 0.5,
                             xref="paper", yref="y", line={"color": "#b4c0cf", "width": 1})
    if (selected and (selected["lookback"], selected["drift_shrinkage"]) in x_pairs
            and (selected["risk_penalty"], selected["turnover_penalty"]) in y_pairs):
        column = x_pairs.index((selected["lookback"], selected["drift_shrinkage"]))
        row = y_pairs.index((selected["risk_penalty"], selected["turnover_penalty"]))
        figure.add_shape(type="rect", x0=column - 0.48, x1=column + 0.48, y0=row - 0.48, y1=row + 0.48,
                         line={"color": "#203047", "width": 3}, fillcolor="rgba(0,0,0,0)")
    return figure


def strategy_returns_figure(
    data=None, strategy=None, initial_date=None,
    message="Click a heatmap cell to inspect its dummy strategy.",
):
    figure = _figure(strategy)
    figure.update_xaxes(title_text="Trade date", showgrid=False)
    figure.update_yaxes(title_text="Cumulative return", tickformat=".1%", gridcolor="#edf1f5", zerolinecolor="#dbe3ed")
    if data is None:
        figure.add_annotation(
            text=message, x=0.5, y=0.5,
            xref="paper", yref="paper", showarrow=False, font={"size": 15, "color": "#63758a"},
        )
        return figure
    # Start at zero on the initial portfolio date, before the first daily return.
    curve = cumulative_returns(data, initial_date)
    figure.add_trace(go.Scatter(
        x=curve.index, y=curve, mode="lines", name=strategy,
        line={"color": "#2563eb", "width": 2.5},
        hovertemplate="%{x|%d %b %Y}<br>Cumulative return: %{y:+.2%}<extra>%{fullData.name}</extra>",
    ))
    figure.update_layout(showlegend=False)
    return figure
