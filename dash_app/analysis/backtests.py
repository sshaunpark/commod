"""Cumulative returns from completed dummy-strategy backtests."""

import pandas as pd


def cumulative_returns(results, initial_date):
    curves = {}
    for strategy, data in results.items():
        daily = data.assign(trade_date=pd.to_datetime(data["trade_date"])).set_index("trade_date").sort_index()
        curves[strategy] = (1 + daily["daily_return"]).cumprod() - 1
    history = pd.DataFrame(curves)
    if not history.empty:
        history.loc[pd.Timestamp(initial_date)] = 0.0
    return history.sort_index()
