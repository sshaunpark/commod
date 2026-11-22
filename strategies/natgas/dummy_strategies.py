"""Dummy Monte Carlo rules producing daily target portfolios, not backtest returns.

The dummy model projects correlated additive price changes from EIA ranks 2–4.
Historical changes across contract rolls, quote gaps, and settlement holidays
are excluded. This pools nearby-contract history by rank; it is an illustrative
dummy forecasting assumption, not a calibrated natural gas pricing model.

Targets are close-of-day snapshots for the following settlement interval. Each
decision uses only observations dated on or before that decision. Actual P&L,
execution, margin, and portfolio NAV belong to the separate backtest evaluator.

    portfolios = generate_dummy_portfolios()
    portfolio = portfolios["dummy_00001"]

Each returned DataFrame has trade_date, contract, position. Position is signed
lots. Parameters and seed are recorded in DataFrame.attrs. No files are saved.
"""

import argparse
from datetime import date
from time import perf_counter, process_time

import numpy as np
import pandas as pd

from data.eia.natgas.prices.api import get_prices
from data.eia.natgas.prices.contracts import FIRST_TRADE_DATE, dated_contract, settlement_dates


NUM_DUMMY_STRATEGIES = 4
DUMMY_MC_PATHS = 1_000
DUMMY_CANDIDATE_COUNT = 20_000  # Base cloud, before deduplication and local candidates.
DUMMY_HORIZON_DAYS = 20
DUMMY_SEED = 42
DUMMY_START_DATE = "2019-01-01"
DUMMY_END_DATE = "2023-12-31"
DUMMY_INITIAL_DATE = "2018-12-31"
DUMMY_LOT_STEP = 10
DUMMY_POSITION_LIMIT = 500
DUMMY_CONTRACT_MULTIPLIER = 10_000  # NYMEX NG: MMBtu per lot; prices are $/MMBtu.
DUMMY_RISK_SCALE_USD = 100_000  # Dummy score normalization, not account capital.


def _dummy_integer(value, name, minimum=1, maximum=None):
    if type(value) is not int or value < minimum or maximum is not None and value > maximum:
        bounds = f"from {minimum} through {maximum}" if maximum is not None else f"at least {minimum}"
        raise ValueError(f"{name} must be an integer {bounds}.")
    return value


def get_dummy_strategy_config(strategy_index: int) -> dict:
    """Return one reproducible dummy configuration, independent of run order.

    Traverse a 10×10×10×10 parameter grid with a coprime stride. Adjacent indices
    vary several parameters; all 10,000 combinations occur without repetition.
    Random seeds do not define the dummy strategy configurations.
    """
    _dummy_integer(strategy_index, "strategy_index", 0, 9_999)
    index = strategy_index * 1_733 % 10_000
    return {
        "dummy_strategy_id": f"dummy_{strategy_index + 1:05d}",
        "lookback": (20, 40, 60, 80, 100, 120, 160, 180, 200, 240)[index // 1_000],
        "risk_penalty": (.02, .04, .08, .12, .2, .3, .5, .8, 1.2, 2)[index // 100 % 10],
        "drift_shrinkage": (.1, .2, .3, .4, .5, .6, .7, .8, .9, 1)[index // 10 % 10],
        "turnover_penalty": (0, 2, 5, 10, 20, 40, 80, 160, 320, 640)[index % 10],
    }


def _dummy_date(value, name):
    timestamp = pd.Timestamp(value)
    if pd.isna(timestamp) or timestamp.tzinfo is not None or timestamp != timestamp.normalize():
        raise ValueError(f"{name} must be a calendar date without a time zone.")
    return timestamp.date()


def _dummy_history(prices, initial_date, end_date):
    """Prepare a settlement-date panel and completed within-contract changes."""
    if prices is None:
        prices = get_prices(start_date=FIRST_TRADE_DATE, end_date=end_date)
    prices = prices.copy()
    prices["trade_date"] = pd.to_datetime(prices["trade_date"])
    prices["value"] = pd.to_numeric(prices["value"])
    if (not prices["trade_date"].eq(prices["trade_date"].dt.normalize()).all()
            or not np.isfinite(prices["value"].to_numpy(dtype=float)).all()):
        raise ValueError("Dummy prices need daily dates and finite values.")
    prices = prices.loc[prices["trade_date"].between(pd.Timestamp(FIRST_TRADE_DATE), pd.Timestamp(end_date))]
    if prices.empty:
        raise ValueError("No historical prices precede the dummy portfolio decisions.")
    calendar = settlement_dates(prices["trade_date"].min().date(), end_date)
    contracts = np.array([[dated_contract(day.date(), rank) for rank in (2, 3, 4)] for day in calendar])
    keys = pd.MultiIndex.from_arrays([calendar.repeat(3), contracts.ravel()], names=["trade_date", "contract"])
    quotes = prices.set_index(["trade_date", "contract"])["value"]
    panel = quotes.reindex(keys).to_numpy().reshape(-1, 3)
    values = pd.DataFrame(panel, index=calendar)
    same_contract = pd.DataFrame(contracts, index=calendar).eq(
        pd.DataFrame(contracts, index=calendar).shift()
    )
    changes = values.diff().where(same_contract).dropna()
    decisions = calendar[calendar >= pd.Timestamp(initial_date)]
    if decisions.empty or decisions[0].date() != initial_date:
        raise ValueError("The dummy initial portfolio requires earlier price history.")
    missing = decisions[values.loc[decisions].isna().any(axis=1)]
    return decisions, pd.DataFrame(contracts, index=calendar).loc[decisions].to_numpy(), changes, missing


def _dummy_candidate_cloud(rng, count):
    """Sample a stable dummy candidate cloud with both small and large holdings."""
    units = DUMMY_POSITION_LIMIT // DUMMY_LOT_STEP
    cloud = rng.integers(-units, units + 1, size=(count, 3))
    cloud[:count // 2] = rng.integers(-10, 11, size=(count // 2, 3))
    return cloud * DUMMY_LOT_STEP


def _dummy_choose_positions(history, config, shocks, cloud, previous, closing_lots):
    """Rank dummy scenario outcomes; do not calculate realized backtest P&L.

    Score in dummy dollars: mean projected profit minus a normalized quadratic
    variance penalty and a per-lot turnover penalty. Scenario and candidate
    randomness is shared across comparable configurations/dates to reduce churn
    caused solely by sampling noise. The previous target and flat are candidates.
    """
    if not np.any(history):
        # A variance floor is numerical protection, not a trading signal.
        return previous.astype("int64")
    drift = history.mean(axis=0) * config["drift_shrinkage"]
    covariance = np.cov(history, rowvar=False)
    # Neighboring futures can be nearly collinear. Preserve zero-variance legs
    # and clip negative roundoff eigenvalues without inventing price noise.
    covariance = .95 * covariance + .05 * np.diag(np.diag(covariance))
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    factor = eigenvectors * np.sqrt(np.maximum(eigenvalues, 0))
    paths = np.einsum("phj,kj->phk", shocks, factor, optimize=False) + drift
    terminal = paths.sum(axis=1) * DUMMY_CONTRACT_MULTIPLIER

    # Add a model-based center and small local moves. Uniform whole-cube
    # sampling alone undersamples sensible small or persistent allocations.
    mean = drift * shocks.shape[1] * DUMMY_CONTRACT_MULTIPLIER
    variance = covariance * shocks.shape[1] * DUMMY_CONTRACT_MULTIPLIER ** 2
    ridge = np.eye(3) * max(float(np.trace(variance) / 3), 1e-12) * 1e-8
    center = np.linalg.solve(variance + ridge, mean) * DUMMY_RISK_SCALE_USD / (2 * config["risk_penalty"])
    center = np.rint(np.clip(center, -DUMMY_POSITION_LIMIT, DUMMY_POSITION_LIMIT) / DUMMY_LOT_STEP) * DUMMY_LOT_STEP
    moves = np.vstack([np.eye(3) * step for step in (-100, -50, -10, 10, 50, 100)])
    candidates = np.vstack([
        cloud, np.zeros((1, 3)), previous, center,
        np.clip(previous + moves, -DUMMY_POSITION_LIMIT, DUMMY_POSITION_LIMIT),
        np.clip(center + moves, -DUMMY_POSITION_LIMIT, DUMMY_POSITION_LIMIT),
    ])
    inactive = np.all(history == 0, axis=0)
    candidates[:, inactive] = previous[inactive]
    candidates = np.unique(candidates, axis=0)
    scenario_profit = np.einsum("pc,kc->pk", terminal, candidates, optimize=False)
    turnover = np.abs(candidates - previous).sum(axis=1) + closing_lots
    scores = (scenario_profit.mean(axis=0)
              - config["risk_penalty"] * scenario_profit.var(axis=0) / DUMMY_RISK_SCALE_USD
              - config["turnover_penalty"] * turnover)
    best = np.flatnonzero(np.isclose(scores, scores.max(), rtol=0, atol=1e-8))
    chosen = best[np.argmin(turnover[best])]
    return candidates[chosen].astype("int64")


def _dummy_generate(
    prices, strategy_indices, *, seed=None, mc_paths=None, candidate_count=None, horizon_days=None,
    start_date=DUMMY_START_DATE, end_date=DUMMY_END_DATE, initial_date=DUMMY_INITIAL_DATE,
):
    """Build dummy targets chronologically, retaining only the final DataFrames."""
    seed = _dummy_integer(DUMMY_SEED if seed is None else seed, "seed", 0)
    mc_paths = _dummy_integer(DUMMY_MC_PATHS if mc_paths is None else mc_paths, "mc_paths", 2)
    candidate_count = _dummy_integer(
        DUMMY_CANDIDATE_COUNT if candidate_count is None else candidate_count, "candidate_count",
    )
    horizon_days = _dummy_integer(
        DUMMY_HORIZON_DAYS if horizon_days is None else horizon_days, "horizon_days", 1, 20,
    )
    start, end, initial = (_dummy_date(value, name) for value, name in (
        (start_date, "start_date"), (end_date, "end_date"), (initial_date, "initial_date"),
    ))
    if not initial < start <= end:
        raise ValueError("Dummy dates must satisfy initial_date < start_date <= end_date.")
    before_start = settlement_dates(initial, date.fromordinal(start.toordinal() - 1))
    if len(before_start) != 1 or before_start[0].date() != initial:
        raise ValueError("initial_date must be the last settlement date before start_date.")
    configs = [get_dummy_strategy_config(index) for index in strategy_indices]
    decisions, contracts, changes, missing = _dummy_history(prices, initial, end)
    # Local generators never alter NumPy's global random state. Sharing these
    # standardized draws makes results independent of strategy count/run order.
    shocks = np.random.default_rng(np.random.SeedSequence([seed, 0])).standard_normal((mc_paths, horizon_days, 3))
    cloud = _dummy_candidate_cloud(np.random.default_rng(np.random.SeedSequence([seed, 1])), candidate_count)
    result = {}
    for config in configs:
        records, prior_targets = [], {}
        for day, symbols in zip(decisions, contracts):
            past = changes.loc[:day].tail(config["lookback"])
            if len(past) < config["lookback"]:
                raise ValueError(f"Insufficient past price changes for {config['dummy_strategy_id']} on {day.date()}.")
            if day - past.index[-1] > pd.Timedelta(days=7):
                raise ValueError(f"Historical prices are stale for the dummy decision on {day.date()}.")
            previous = np.array([prior_targets.get(symbol, 0) for symbol in symbols])
            closing_lots = sum(abs(lots) for symbol, lots in prior_targets.items() if symbol not in symbols)
            targets = _dummy_choose_positions(past.to_numpy(), config, shocks, cloud, previous, closing_lots)
            records.extend((day, symbol, int(lots)) for symbol, lots in zip(symbols, targets))
            prior_targets = dict(zip(symbols, targets))
        portfolio = pd.DataFrame(records, columns=["trade_date", "contract", "position"])
        portfolio.attrs = {
            "dummy": True,
            "dummy_strategy_id": config["dummy_strategy_id"],
            "dummy_parameters": dict(config),
            "dummy_seed": seed,
            "dummy_mc_paths": mc_paths,
            "dummy_candidate_count": candidate_count,
            "dummy_horizon_days": horizon_days,
            "dummy_position_timing": "Closing targets for the following settlement interval.",
            "missing_quote_dates": [day.date().isoformat() for day in missing],
        }
        result[config["dummy_strategy_id"]] = portfolio
    return result


def generate_dummy_portfolios(prices: pd.DataFrame | None = None, *, num_strategies=None, **kwargs) -> dict[str, pd.DataFrame]:
    """Return one in-memory daily target table per dummy configuration.

    With no price argument, read the configured SQLite database without writing
    to it. Override seed, mc_paths, candidate_count, horizon_days, or date bounds
    through keyword arguments. Defaults are the constants at the top of the file.
    Missing source quotes are listed in attrs; no actual prices are filled in.
    """
    count = _dummy_integer(
        NUM_DUMMY_STRATEGIES if num_strategies is None else num_strategies, "num_strategies", 1, 10_000,
    )
    return _dummy_generate(prices, range(count), **kwargs)


def generate_dummy_portfolio(strategy_index: int = 0, prices: pd.DataFrame | None = None, **kwargs) -> pd.DataFrame:
    """Generate one dummy configuration; the index is zero-based and stable.

    Accepts the same workload/date keyword overrides as generate_dummy_portfolios.
    This permits one configuration per future Batch job without generating the
    other portfolios or depending on their execution order.
    """
    config = get_dummy_strategy_config(strategy_index)
    return _dummy_generate(prices, [strategy_index], **kwargs)[config["dummy_strategy_id"]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate dummy Monte Carlo portfolios in memory.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--strategy-index", type=int, help="Generate one zero-based dummy configuration.")
    group.add_argument("--num-strategies", type=int, help="Override NUM_DUMMY_STRATEGIES for this run.")
    args = parser.parse_args()
    print("Generating dummy Monte Carlo portfolios...", flush=True)
    wall_start, cpu_start = perf_counter(), process_time()
    if args.strategy_index is None:
        portfolios = generate_dummy_portfolios(num_strategies=args.num_strategies)
    else:
        frame = generate_dummy_portfolio(args.strategy_index)
        portfolios = {frame.attrs["dummy_strategy_id"]: frame}
    for dummy_id, frame in portfolios.items():
        print(f"{dummy_id}: {len(frame):,} positions, {frame.trade_date.nunique():,} daily snapshots; "
              f"parameters={frame.attrs['dummy_parameters']}")
    print(f"Dummy portfolio generation: {perf_counter() - wall_start:.2f}s elapsed, "
          f"{process_time() - cpu_start:.2f}s CPU. No files saved.")
