"""Settlement-to-settlement futures P&L from independently generated targets.

Targets execute at the close, after that day's P&L on prior holdings. There are
no commissions, slippage, margin constraints, or interest on collateral here.
When a needed quote is missing, defer the entire rebalance and carry the last
available marks.
"""

import numpy as np
import pandas as pd


INITIAL_CAPITAL = 100_000_000
CONTRACT_MULTIPLIER = 10_000


def calculate_returns(
    portfolios: pd.DataFrame, prices: pd.DataFrame, *, initial_capital=INITIAL_CAPITAL,
    contract_multiplier=CONTRACT_MULTIPLIER, gap_policy="carry",
) -> pd.DataFrame:
    """Return the date, daily P&L, return, and NAV.

The first portfolio establishes initial holdings and is excluded from returns.
Returns use previous closing NAV. Carrying stale marks can report zero P&L
on an unquoted day and a catch-up movement when quotes resume; no future quotes
are used. A missing quote for an initial holding always prevents initialization.
"""
    if not np.isfinite(initial_capital) or initial_capital <= 0:
        raise ValueError("initial_capital must be finite and positive.")
    if not np.isfinite(contract_multiplier) or contract_multiplier <= 0:
        raise ValueError("contract_multiplier must be finite and positive.")
    if gap_policy not in {"carry", "raise"}:
        raise ValueError("gap_policy must be 'carry' or 'raise'.")
    targets = portfolios.assign(trade_date=pd.to_datetime(portfolios["trade_date"])).pivot(
        index="trade_date", columns="contract", values="position",
    ).fillna(0).sort_index()
    if len(targets) < 2 or not np.isfinite(targets.to_numpy()).all():
        raise ValueError("Backtests need initial holdings and subsequent finite daily targets.")
    quotes = prices.assign(trade_date=pd.to_datetime(prices["trade_date"])).pivot(
        index="trade_date", columns="contract", values="value",
    ).reindex(index=targets.index, columns=targets.columns)

    holdings = np.zeros(len(targets.columns))
    last_marks = np.full(len(targets.columns), np.nan)
    nav, records = float(initial_capital), []
    for index, (day, desired, observed) in enumerate(zip(targets.index, targets.to_numpy(), quotes.to_numpy())):
        held = holdings != 0
        needed = held | (desired != 0)
        missing = needed & ~np.isfinite(observed)
        if missing.any() and (index == 0 or gap_policy == "raise"):
            symbols = ", ".join(targets.columns[missing])
            raise ValueError(f"Missing settlement prices on {day.date()}: {symbols}.")
        marks = np.where(np.isfinite(observed), observed, last_marks)
        pnl = float(np.dot(holdings[held], marks[held] - last_marks[held]) * contract_multiplier)
        daily_return = pnl / nav
        nav += pnl
        if nav <= 0:
            raise ValueError(f"Backtest NAV is exhausted on {day.date()}.")
        if not missing.any():
            holdings = desired.copy()
        last_marks = marks
        if index:
            records.append((day, pnl, daily_return, nav))

    result = pd.DataFrame(records, columns=[
        "trade_date", "pnl", "daily_return", "nav",
    ])
    result.attrs = {
        "initial_capital": initial_capital,
        "contract_multiplier": contract_multiplier,
        "return_definition": "Daily P&L divided by previous closing NAV.",
        "execution": "Close targets execute after P&L on prior holdings; no costs or collateral interest.",
        "gap_policy": gap_policy,
        "gap_execution": "Hold prior positions and carry last marks whenever a needed quote is missing.",
        "portfolio_input": "Target holdings; deferred rebalances can leave actual holdings different from targets.",
    }
    return result
