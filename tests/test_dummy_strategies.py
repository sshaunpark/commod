"""Dummy portfolio generation checks using synthetic, test-only prices."""

from datetime import date
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd
import pytest

from data.eia.natgas.prices.contracts import dated_contract, settlement_dates
from strategies.natgas import dummy_strategies as provider


FAST_DUMMY_SETTINGS = {
    "mc_paths": 16,
    "candidate_count": 16,
    "horizon_days": 3,
    "seed": 731,
    "start_date": "2019-01-01",
    "end_date": "2019-01-10",
    "initial_date": "2018-12-31",
}


@pytest.fixture
def dummy_prices():
    """Provide varied synthetic prices and enough history for every dummy profile."""
    observations = []
    for index, day in enumerate(settlement_dates(date(2018, 1, 2), date(2019, 2, 8))):
        for rank in (2, 3, 4):
            value = (3 + rank / 5 + 0.0008 * index
                     + 0.035 * np.sin(index / 7 + rank / 5)
                     + 0.019 * np.cos(index / (3 + rank))
                     + 0.0015 * index * np.sin(rank))
            observations.append((day, dated_contract(day.date(), rank), value))
    return pd.DataFrame(observations, columns=["trade_date", "contract", "value"])


def test_dummy_default_four_histories_have_initial_snapshot_and_daily_dated_holdings(dummy_prices):
    portfolios = provider.generate_dummy_portfolios(dummy_prices, **FAST_DUMMY_SETTINGS)

    assert list(portfolios) == ["dummy_00001", "dummy_00002", "dummy_00003", "dummy_00004"]
    expected_dates = pd.DatetimeIndex([
        "2018-12-31", "2019-01-02", "2019-01-03", "2019-01-04",
        "2019-01-07", "2019-01-08", "2019-01-09", "2019-01-10",
    ])
    for portfolio in portfolios.values():
        assert portfolio.columns.tolist() == ["trade_date", "contract", "position"]
        assert portfolio.groupby("trade_date").size().eq(3).all()
        pd.testing.assert_index_equal(pd.DatetimeIndex(portfolio["trade_date"].unique()), expected_dates)
        assert not portfolio.duplicated(["trade_date", "contract"]).any()
        assert pd.api.types.is_integer_dtype(portfolio["position"])
        assert portfolio["position"].between(-500, 500).all()
        assert portfolio["position"].mod(10).eq(0).all()
        assert portfolio["trade_date"].is_monotonic_increasing
        for day, holdings in portfolio.groupby("trade_date"):
            assert set(holdings["contract"]) == {dated_contract(day.date(), rank) for rank in (2, 3, 4)}


def test_dummy_top_level_constants_control_default_workload(dummy_prices, monkeypatch):
    monkeypatch.setattr(provider, "NUM_DUMMY_STRATEGIES", 2)
    monkeypatch.setattr(provider, "DUMMY_MC_PATHS", 16)
    monkeypatch.setattr(provider, "DUMMY_CANDIDATE_COUNT", 16)
    monkeypatch.setattr(provider, "DUMMY_HORIZON_DAYS", 3)
    settings = {name: value for name, value in FAST_DUMMY_SETTINGS.items()
                if name in ("start_date", "end_date", "initial_date", "seed")}

    portfolios = provider.generate_dummy_portfolios(dummy_prices, **settings)

    assert list(portfolios) == ["dummy_00001", "dummy_00002"]
    assert all(portfolio.attrs["dummy_mc_paths"] == 16 for portfolio in portfolios.values())
    assert all(portfolio.attrs["dummy_horizon_days"] == 3 for portfolio in portfolios.values())


def test_dummy_runs_are_seeded_and_leave_input_and_global_random_state_intact(dummy_prices):
    original = dummy_prices.copy(deep=True)
    random_state = np.random.get_state()
    first = provider.generate_dummy_portfolios(dummy_prices, num_strategies=2, **FAST_DUMMY_SETTINGS)
    second = provider.generate_dummy_portfolios(dummy_prices, num_strategies=2, **FAST_DUMMY_SETTINGS)

    for name in first:
        pd.testing.assert_frame_equal(first[name], second[name])
    pd.testing.assert_frame_equal(dummy_prices, original)
    after = np.random.get_state()
    assert random_state[0] == after[0]
    np.testing.assert_array_equal(random_state[1], after[1])
    assert random_state[2:] == after[2:]


def test_dummy_constant_history_does_not_turn_sampling_noise_into_exposure(dummy_prices):
    constant = dummy_prices.copy()
    constant["value"] = 3.0
    portfolios = provider.generate_dummy_portfolios(constant, **FAST_DUMMY_SETTINGS)

    for portfolio in portfolios.values():
        initial = portfolio.loc[portfolio["trade_date"].eq("2018-12-31"), "position"]
        assert initial.eq(0).all(), "With no observed price changes, the dummy forecast must favor flat."
        assert portfolio["position"].eq(0).all()


def test_dummy_strategy_runs_independently_of_other_configurations(dummy_prices):
    together = provider.generate_dummy_portfolios(dummy_prices, num_strategies=4, **FAST_DUMMY_SETTINGS)
    alone = provider.generate_dummy_portfolio(2, dummy_prices, **FAST_DUMMY_SETTINGS)
    prefix = provider.generate_dummy_portfolios(dummy_prices, num_strategies=1, **FAST_DUMMY_SETTINGS)

    pd.testing.assert_frame_equal(alone, together["dummy_00003"])
    pd.testing.assert_frame_equal(prefix["dummy_00001"], together["dummy_00001"])


def test_dummy_later_quotes_cannot_change_earlier_portfolios(dummy_prices):
    original = provider.generate_dummy_portfolio(0, dummy_prices, **FAST_DUMMY_SETTINGS)
    changed = dummy_prices.copy()
    future = changed["trade_date"].gt("2019-01-04")
    changed.loc[future, "value"] = changed.loc[future, "value"] * 15 + 80
    regenerated = provider.generate_dummy_portfolio(0, changed, **FAST_DUMMY_SETTINGS)

    pd.testing.assert_frame_equal(
        original.loc[original["trade_date"].le("2019-01-04")].reset_index(drop=True),
        regenerated.loc[regenerated["trade_date"].le("2019-01-04")].reset_index(drop=True),
    )


def test_dummy_extending_requested_period_keeps_existing_targets(dummy_prices):
    short_settings = {**FAST_DUMMY_SETTINGS, "end_date": "2019-01-04"}
    short = provider.generate_dummy_portfolio(1, dummy_prices, **short_settings)
    longer = provider.generate_dummy_portfolio(1, dummy_prices, **FAST_DUMMY_SETTINGS)

    pd.testing.assert_frame_equal(
        short,
        longer.loc[longer["trade_date"].le("2019-01-04")].reset_index(drop=True),
    )


def test_dummy_holiday_quotes_do_not_become_decisions_or_change_estimates(dummy_prices):
    original = provider.generate_dummy_portfolio(1, dummy_prices, **FAST_DUMMY_SETTINGS)
    holiday = pd.Timestamp("2019-01-01")
    extra = pd.DataFrame([
        (holiday, contract, 1e12) for contract in ("NGH19", "NGJ19", "NGK19")
    ], columns=dummy_prices.columns)
    with_holiday = pd.concat([dummy_prices, extra], ignore_index=True)
    regenerated = provider.generate_dummy_portfolio(1, with_holiday, **FAST_DUMMY_SETTINGS)

    assert not regenerated["trade_date"].eq(holiday).any()
    pd.testing.assert_frame_equal(original, regenerated)


def test_dummy_quote_gaps_keep_daily_portfolio_snapshots(dummy_prices):
    missing_day = pd.Timestamp("2019-01-04")
    incomplete = dummy_prices.loc[dummy_prices["trade_date"].ne(missing_day)].copy()
    portfolio = provider.generate_dummy_portfolio(0, incomplete, **FAST_DUMMY_SETTINGS)

    assert portfolio.loc[portfolio["trade_date"].eq(missing_day)].shape[0] == 3
    assert missing_day in pd.DatetimeIndex(portfolio.attrs["missing_quote_dates"])


def test_dummy_contracts_roll_using_expiration_dates(dummy_prices):
    portfolio = provider.generate_dummy_portfolio(
        0, dummy_prices, **{**FAST_DUMMY_SETTINGS, "end_date": "2019-01-30"},
    )

    assert set(portfolio.loc[portfolio["trade_date"].eq("2019-01-29"), "contract"]) == {
        "NGH19", "NGJ19", "NGK19",
    }
    assert set(portfolio.loc[portfolio["trade_date"].eq("2019-01-30"), "contract"]) == {
        "NGJ19", "NGK19", "NGM19",
    }


def test_dummy_roll_gaps_in_price_levels_do_not_become_historical_price_changes(dummy_prices):
    original = provider.generate_dummy_portfolio(1, dummy_prices, **FAST_DUMMY_SETTINGS)
    shifted = dummy_prices.copy()
    offsets = {contract: number * 10 for number, contract in enumerate(sorted(shifted["contract"].unique()))}
    shifted["value"] += shifted["contract"].map(offsets)
    regenerated = provider.generate_dummy_portfolio(1, shifted, **FAST_DUMMY_SETTINGS)

    pd.testing.assert_frame_equal(original, regenerated)


def test_dummy_portfolio_generation_has_no_storage_side_effects(dummy_prices, monkeypatch):
    def unexpected_write(*args, **kwargs):
        raise AssertionError("Dummy portfolio generation must return DataFrames without writing files or SQLite.")

    monkeypatch.setattr(pd.DataFrame, "to_csv", unexpected_write)
    monkeypatch.setattr(pd.DataFrame, "to_pickle", unexpected_write)
    monkeypatch.setattr(pd.DataFrame, "to_parquet", unexpected_write)
    monkeypatch.setattr(Path, "write_text", unexpected_write)
    monkeypatch.setattr(Path, "write_bytes", unexpected_write)
    monkeypatch.setattr(sqlite3, "connect", unexpected_write)

    portfolio = provider.generate_dummy_portfolio(0, dummy_prices, **FAST_DUMMY_SETTINGS)
    assert len(portfolio) == 24


def test_dummy_profiles_vary_decision_parameters_and_support_later_strategy_indices():
    profiles = [provider.get_dummy_strategy_config(index) for index in range(4)]
    decisions = [tuple(profile[name] for name in (
        "lookback", "risk_penalty", "turnover_penalty", "drift_shrinkage",
    )) for profile in profiles]

    assert len(set(decisions)) == 4
    later = provider.get_dummy_strategy_config(9999)
    assert later == provider.get_dummy_strategy_config(9999)
    assert later["lookback"] > 0
    assert all(np.isfinite(later[name]) for name in ("risk_penalty", "turnover_penalty", "drift_shrinkage"))


def test_dummy_grid_has_ten_thousand_distinct_parameter_configurations():
    settings = [provider.get_dummy_strategy_config(index) for index in range(10_000)]
    combinations = {tuple(config[name] for name in (
        "lookback", "risk_penalty", "turnover_penalty", "drift_shrinkage",
    )) for config in settings}
    assert len(combinations) == 10_000


def test_dummy_constant_legs_do_not_acquire_exposure_from_numerical_noise():
    rng = np.random.default_rng(4)
    history = np.column_stack([rng.normal(0, .03, 20), np.zeros((20, 2))])
    shocks = np.random.default_rng(42).standard_normal((1_000, 20, 3))
    cloud = provider._dummy_candidate_cloud(np.random.default_rng(43), 128)
    target = provider._dummy_choose_positions(
        history, provider.get_dummy_strategy_config(0), shocks, cloud, np.zeros(3), 0,
    )
    assert target[1:].tolist() == [0, 0]


@pytest.mark.parametrize("field,value", [
    ("num_strategies", 0), ("num_strategies", 10001), ("num_strategies", True),
    ("mc_paths", 1), ("mc_paths", 3.5), ("mc_paths", False),
    ("candidate_count", 0), ("candidate_count", True),
    ("horizon_days", 0), ("horizon_days", 21), ("horizon_days", True),
    ("seed", -1), ("seed", True),
])
def test_dummy_invalid_workload_settings_are_rejected(dummy_prices, field, value):
    settings = {**FAST_DUMMY_SETTINGS, "num_strategies": 1, field: value}
    with pytest.raises(ValueError):
        provider.generate_dummy_portfolios(dummy_prices, **settings)


@pytest.mark.parametrize("index", [-1, 10000, True, "1"])
def test_dummy_invalid_strategy_indices_are_rejected(index):
    with pytest.raises(ValueError):
        provider.get_dummy_strategy_config(index)


@pytest.mark.parametrize("mutation,error", [
    ("missing-column", KeyError), ("duplicate", ValueError),
    ("nonnumeric", ValueError), ("infinite", ValueError),
])
def test_dummy_malformed_prices_are_rejected(dummy_prices, mutation, error):
    malformed = dummy_prices.copy()
    if mutation == "missing-column":
        malformed = malformed.drop(columns="contract")
    elif mutation == "duplicate":
        malformed = pd.concat([malformed, malformed.iloc[:1]], ignore_index=True)
    elif mutation == "nonnumeric":
        malformed["value"] = malformed["value"].astype(object)
        malformed.loc[0, "value"] = "not-a-price"
    else:
        malformed.loc[0, "value"] = np.inf
    with pytest.raises(error):
        provider.generate_dummy_portfolio(0, malformed, **FAST_DUMMY_SETTINGS)


def test_dummy_insufficient_past_prices_cannot_be_replaced_with_future_warmup(dummy_prices):
    too_short = dummy_prices.loc[dummy_prices["trade_date"].ge("2018-12-01")].copy()
    with pytest.raises(ValueError):
        provider.generate_dummy_portfolio(0, too_short, **FAST_DUMMY_SETTINGS)


@pytest.mark.parametrize("settings", [
    {"start_date": "2019-01-11", "end_date": "2019-01-10"},
    {"initial_date": "2019-01-01"},  # Settlement holiday.
    {"initial_date": "2018-12-28"},  # Omits the actual Dec 31 starting snapshot.
])
def test_dummy_invalid_history_boundaries_are_rejected(dummy_prices, settings):
    with pytest.raises(ValueError):
        provider.generate_dummy_portfolio(0, dummy_prices, **{**FAST_DUMMY_SETTINGS, **settings})
