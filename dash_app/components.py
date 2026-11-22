"""Shared dashboard presentation components."""

from dash import dcc, html


def control_field(label, control):
    return html.Div(
        [html.Label(label, htmlFor=control.id, className="control-label"), control],
        className="control-field",
    )


def chart_panel(controls, figure, *, graph_id="storage-seasonality", note=None):
    return html.Section([
        html.Div(controls, className="chart-controls"),
        dcc.Loading(
            dcc.Graph(
                id=graph_id, figure=figure, responsive=True, className="seasonality-chart",
                config={"displaylogo": False, "responsive": True, "scrollZoom": False},
            ),
            type="circle", color="#2563eb", delay_show=150,
            overlay_style={"visibility": "visible"},
        ),
        html.P(note or "Each year is aligned by month and day. Hover over a line for its reporting date and value.",
               className="chart-note"),
    ], className="chart-panel")
