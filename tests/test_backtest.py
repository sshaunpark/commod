"""Verify futures accounting independently of dummy strategy selection."""

import numpy as np
import pandas as pd
import pytest

from backtests.natgas.backtest import calculate_returns


def portfolios(rows):
    return pd.DataFrame(rows, columns=["trade_date", "contract", "position"])


def prices(rows):
    return pd.DataFrame(rows, columns=["trade_date", "contract", "value"])


def test_prior_holdings_drive_pnl_and_returns_use_previous_nav():
    targets = portfolios([("2018-12-31", "NGH19", 10), ("2019-01-02", "NGH19", -10),
                          ("2019-01-03", "NGH19", -10)])
    quotes = prices([("2018-12-31", "NGH19", 3), ("2019-01-02", "NGH19", 3.1),
                     ("2019-01-03", "NGH19", 2.9)])
    result = calculate_returns(targets, quotes, initial_capital=1_000_000)
    np.testing.assert_allclose(result.pnl, [10_000, 20_000])
    np.testing.assert_allclose(result.nav, [1_010_000, 1_030_000])
    np.testing.assert_allclose(result.daily_return, [.01, 20_000 / 1_010_000])
    assert result.trade_date.tolist() == list(pd.to_datetime(["2019-01-02", "2019-01-03"]))
    assert result.columns.tolist() == ["trade_date", "pnl", "daily_return", "nav"]


def test_roll_values_old_contract_before_opening_new_contract():
    targets = portfolios([("2019-01-29", "NGH19", 10), ("2019-01-30", "NGJ19", 20),
                          ("2019-01-31", "NGJ19", 20)])
    quotes = prices([("2019-01-29", "NGH19", 3), ("2019-01-30", "NGH19", 3.05),
                     ("2019-01-30", "NGJ19", 6), ("2019-01-31", "NGJ19", 6.1)])
    np.testing.assert_allclose(calculate_returns(targets, quotes).pnl, [5_000, 20_000])


def test_quote_gap_carries_marks_and_positions_then_catches_up():
    targets = portfolios([("2018-12-31", "NGH19", 10), ("2019-01-02", "NGH19", 30),
                          ("2019-01-03", "NGH19", 20)])
    quotes = prices([("2018-12-31", "NGH19", 3), ("2019-01-03", "NGH19", 3.2)])
    original = quotes.copy()
    result = calculate_returns(targets, quotes, initial_capital=1_000_000)
    np.testing.assert_allclose(result.pnl, [0, 20_000])
    np.testing.assert_allclose(result.daily_return, [0, .02])
    pd.testing.assert_frame_equal(quotes, original)
    with pytest.raises(ValueError, match="Missing settlement prices on 2019-01-02"):
        calculate_returns(targets, quotes, gap_policy="raise")


def test_partial_gap_marks_quoted_legs_and_defers_the_entire_rebalance():
    targets = portfolios([(day, contract, size) for day, size in (
        ("2018-12-31", 10), ("2019-01-02", 30), ("2019-01-03", 20),
    ) for contract in ("NGH19", "NGJ19")])
    quotes = prices([("2018-12-31", "NGH19", 3), ("2018-12-31", "NGJ19", 4),
                     ("2019-01-02", "NGJ19", 4.1), ("2019-01-03", "NGH19", 3.2),
                     ("2019-01-03", "NGJ19", 4.2)])
    result = calculate_returns(targets, quotes)
    np.testing.assert_allclose(result.pnl, [10_000, 30_000])


def test_initial_positions_cannot_be_filled_using_future_prices():
    targets = portfolios([("2018-12-31", "NGH19", 10), ("2019-01-02", "NGH19", 10)])
    quotes = prices([("2019-01-02", "NGH19", 3)])
    with pytest.raises(ValueError, match="Missing settlement prices on 2018-12-31"):
        calculate_returns(targets, quotes)


@pytest.mark.parametrize("capital", [0, -1, float("inf")])
def test_capital_must_define_a_valid_return_denominator(capital):
    with pytest.raises(ValueError, match="initial_capital"):
        calculate_returns(pd.DataFrame(), pd.DataFrame(), initial_capital=capital)
