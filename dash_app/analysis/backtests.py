"""Annualized Sharpe ratios for dummy strategies, with a zero risk-free rate."""

from itertools import product
from math import sqrt

import pandas as pd


TRADING_DAYS = 252
PARAMETERS = ("lookback", "risk_penalty", "drift_shrinkage", "turnover_penalty")


def strategy_metrics(data):
    """Use arithmetic daily returns and sample standard deviation (ddof=1).

    Sharpe = sqrt(252) * mean(daily_return) / std(daily_return).
    Fewer than two observations or constant returns give an undefined Sharpe.
    """
    returns = data["daily_return"].dropna()
    volatility = returns.std(ddof=1) if returns.nunique() > 1 else 0.0
    return {
        "sharpe": float(sqrt(TRADING_DAYS) * returns.mean() / volatility) if volatility > 0 else None,
        "observations": len(returns),
        "total_return": float((1 + returns).prod() - 1) if len(returns) else None,
    }


def parameter_axes(records):
    values = {name: sorted({row[name] for row in records}) for name in PARAMETERS}
    return (
        list(product(values["lookback"], values["drift_shrinkage"])),
        list(product(values["risk_penalty"], values["turnover_penalty"])),
    )


def parameter_cell(x, y):
    """Decode the paired axis labels supplied in Dash's heatmap click payload."""
    lookback, drift = map(float, x.split("|"))
    risk, turnover = map(float, y.split("|"))
    return {"lookback": int(lookback), "drift_shrinkage": drift,
            "risk_penalty": risk, "turnover_penalty": turnover}


def strategy_for_cell(records, cell):
    if not cell:
        return None
    return next((row for row in records if all(row[name] == cell[name] for name in PARAMETERS)), None)


def cumulative_returns(data, initial_date):
    daily = data.assign(trade_date=pd.to_datetime(data["trade_date"])).set_index("trade_date").sort_index()
    curve = (1 + daily["daily_return"]).cumprod() - 1
    curve.loc[pd.Timestamp(initial_date)] = 0.0
    return curve.sort_index()
