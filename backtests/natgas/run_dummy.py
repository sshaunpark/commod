"""Save reproducible dummy-strategy experiments on local disk or S3."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from importlib.metadata import version
from io import BytesIO
from multiprocessing import get_context
import os
from pathlib import Path
import platform
from time import perf_counter, process_time
from uuid import uuid4

import pandas as pd

from backtests.natgas.backtest import CONTRACT_MULTIPLIER, INITIAL_CAPITAL, calculate_returns
from data.eia.natgas.prices.api import get_prices
from strategies.natgas import dummy_strategies as dummy
from system.artifacts import ArtifactStore
from system.execution import execution_info, pinned_image
from utilities.hash import compute_hash


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_PREFIX = "backtests/natgas"
LOCAL_WORKERS = 4


def _runtime():
    return {
        "python": platform.python_version(), "platform": platform.platform(),
        "packages": {name: version(name) for name in ("numpy", "pandas", "pyarrow", "boto3", "python-dateutil")},
    }


def _verified_read(store, name, digest):
    content = store.read(name)
    if compute_hash(content) != digest:
        raise ValueError(f"Artifact checksum mismatch: {store.location(name)}")
    return content


def _dummy_position_settings():
    return {
        "lot_step": dummy.DUMMY_LOT_STEP, "position_limit": dummy.DUMMY_POSITION_LIMIT,
        "risk_scale_usd": dummy.DUMMY_RISK_SCALE_USD,
        "forecast_contract_multiplier": dummy.DUMMY_CONTRACT_MULTIPLIER,
    }


def _check_environment(manifest):
    runtime = _runtime()
    execution = execution_info(PROJECT_ROOT)
    if execution["container_image"] != manifest["container_image"]:
        raise ValueError("Run this job using the container image recorded in run.json.")
    if manifest["dummy_position_settings"] != _dummy_position_settings():
        raise ValueError("The run's dummy position settings do not match the executing code/image.")
    if not execution["container_image"] and (
        runtime["packages"] != manifest["runtime"]["packages"]
        or execution["source"]["git_commit"] != manifest["source"]["git_commit"]
    ):
        raise ValueError("Use this local run's recorded Git commit and package versions, or create a new run.")
    return runtime, execution


def prepare_dummy_run(
    store: ArtifactStore, prices=None, *, strategy_indices=None, snapshot_id=None,
    settings=None, initial_capital=INITIAL_CAPITAL, gap_policy="carry", container_image=None,
):
    """Save one shared input snapshot and manifest before any dummy jobs start."""
    execution = execution_info(PROJECT_ROOT)
    if container_image is not None:
        container_image = pinned_image(container_image)
    indices = list(range(dummy.NUM_DUMMY_STRATEGIES) if strategy_indices is None else strategy_indices)
    if not indices or len(indices) != len(set(indices)):
        raise ValueError("Select distinct dummy strategy indices.")
    for index in indices:
        dummy.get_dummy_strategy_config(index)
    resolved = {
        "seed": dummy.DUMMY_SEED, "mc_paths": dummy.DUMMY_MC_PATHS,
        "candidate_count": dummy.DUMMY_CANDIDATE_COUNT, "horizon_days": dummy.DUMMY_HORIZON_DAYS,
        "start_date": dummy.DUMMY_START_DATE, "end_date": dummy.DUMMY_END_DATE,
        "initial_date": dummy.DUMMY_INITIAL_DATE, **(settings or {}),
    }
    if snapshot_id is None:
        prices = get_prices() if prices is None else prices.copy()
        prices["trade_date"] = pd.to_datetime(prices["trade_date"])
        prices = prices[["trade_date", "contract", "value"]].astype({"value": "float64"})
        prices = prices.sort_values(["trade_date", "contract"]).reset_index(drop=True)
        prices.attrs = {}
        content = prices.to_parquet(index=False)
        snapshot_id = compute_hash(content)
        store.write(f"{ARTIFACT_PREFIX}/prices/{snapshot_id}.parquet", content)
    else:
        _verified_read(store, f"{ARTIFACT_PREFIX}/prices/{snapshot_id}.parquet", snapshot_id)

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:12]
    prefix = f"{ARTIFACT_PREFIX}/runs/{run_id}"
    manifest = {
        "format_version": 2, "dummy": True, "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "price_snapshot": {"path": f"{ARTIFACT_PREFIX}/prices/{snapshot_id}.parquet", "sha256": snapshot_id},
        "source": execution["source"],
        "container_image": container_image or execution["container_image"],
        "prepared_by": execution["execution_mode"], "runtime": _runtime(),
        "strategy_indices": indices, "dummy_settings": resolved,
        "dummy_position_settings": _dummy_position_settings(),
        "backtest_settings": {
            "initial_capital": initial_capital, "contract_multiplier": CONTRACT_MULTIPLIER,
            "gap_policy": gap_policy,
        },
    }
    store.write_json(f"{prefix}/run.json", manifest)
    return manifest


def run_dummy_strategy(store: ArtifactStore, run_id: str, strategy_index: int):
    """Run one dummy configuration, or return its already completed result."""
    run_prefix = f"{ARTIFACT_PREFIX}/runs/{run_id}"
    manifest = store.read_json(f"{run_prefix}/run.json")
    if strategy_index not in manifest["strategy_indices"]:
        raise ValueError("The requested dummy strategy is not part of this run.")
    config = dummy.get_dummy_strategy_config(strategy_index)
    prefix = f"{run_prefix}/{config['dummy_strategy_id']}"
    if store.exists(f"{prefix}/result.json"):
        result = store.read_json(f"{prefix}/result.json")
        for name, digest in result["files"].items():
            _verified_read(store, f"{prefix}/{name}", digest)
        return result
    runtime, execution = _check_environment(manifest)

    snapshot = manifest["price_snapshot"]
    prices = pd.read_parquet(BytesIO(_verified_read(store, snapshot["path"], snapshot["sha256"])))
    parameters = {
        "dummy": True, "strategy_index": strategy_index, "dummy_strategy": config,
        "dummy_settings": manifest["dummy_settings"], "dummy_position_settings": manifest["dummy_position_settings"],
        "backtest_settings": manifest["backtest_settings"],
        "price_snapshot": snapshot, **execution,
    }
    store.write_json(f"{prefix}/parameters.json", parameters)
    started, cpu_started = perf_counter(), process_time()
    print(f"Generating {config['dummy_strategy_id']} (PID {os.getpid()})...", flush=True)
    portfolios = dummy.generate_dummy_portfolio(strategy_index, prices, **manifest["dummy_settings"])
    daily_returns = calculate_returns(portfolios, prices, **manifest["backtest_settings"])
    files = {}
    for name, frame in (("dummy_portfolios.parquet", portfolios), ("daily_returns.parquet", daily_returns)):
        content = frame.to_parquet(index=False)
        store.write(f"{prefix}/{name}", content)
        files[name] = compute_hash(content)
    files["parameters.json"] = compute_hash(store.read(f"{prefix}/parameters.json"))
    result = {
        "dummy": True, "status": "complete", "strategy_index": strategy_index,
        "dummy_strategy_id": config["dummy_strategy_id"], "files": files,
        "portfolio_rows": len(portfolios), "return_rows": len(daily_returns),
        "runtime": runtime,
        **execution,
        "backtest_conventions": daily_returns.attrs,
        "worker_pid": os.getpid(),
        "elapsed_seconds": perf_counter() - started,
        "cpu_seconds": process_time() - cpu_started,
    }
    store.write_json(f"{prefix}/result.json", result)
    print(f"Saved {config['dummy_strategy_id']}: {len(daily_returns):,} daily returns, "
          f"{perf_counter() - started:.2f}s.", flush=True)
    return result


def _run_dummy_job(storage_root, run_id, strategy_index):
    # Each process owns its storage client; SDK clients never cross processes.
    return run_dummy_strategy(ArtifactStore(storage_root), run_id, strategy_index)


def run_local_strategies(storage_root, run_id, strategy_indices):
    """Execute independent dummy jobs with at most four worker processes."""
    indices = list(strategy_indices)
    started = perf_counter()
    if len(indices) == 1:
        return [_run_dummy_job(storage_root, run_id, indices[0])]
    print(f"Running {len(indices)} dummy strategies with {LOCAL_WORKERS} worker processes...", flush=True)
    thread_variables = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
    previous = {name: os.environ.get(name) for name in thread_variables}
    results, failures = [], []
    try:
        os.environ.update({name: "1" for name in thread_variables})
        with ProcessPoolExecutor(max_workers=LOCAL_WORKERS, mp_context=get_context("spawn")) as pool:
            futures = {pool.submit(_run_dummy_job, str(storage_root), run_id, index): index for index in indices}
            for future in as_completed(futures):
                try:
                    result = future.result()
                    results.append(result)
                    print(f"Completed {len(results)}/{len(indices)}: {result['dummy_strategy_id']} "
                          f"(PID {result.get('worker_pid')}).", flush=True)
                except Exception as error:
                    failures.append(error)
                    print(f"Dummy strategy index {futures[future]} failed: {error}", flush=True)
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    if failures:
        raise ExceptionGroup("Local dummy strategy jobs failed", failures)
    print(f"Completed {len(results)} dummy strategies with {LOCAL_WORKERS} workers "
          f"in {perf_counter() - started:.2f}s.", flush=True)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executor", choices=("local", "batch"), default="local")
    parser.add_argument("--storage-root", help="Local directory or s3://bucket/prefix; Batch uses its job definition's root.")
    parser.add_argument("--batch-job-queue", default="commod-dummy-backtests")
    parser.add_argument("--batch-job-definition", default="commod-dummy-backtests")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--strategy-index", type=int)
    group.add_argument("--num-strategies", type=int)
    reference = parser.add_mutually_exclusive_group()
    reference.add_argument("--run-id", help="Continue an existing run with its saved settings and price snapshot.")
    reference.add_argument("--repeat-run", help="Create a new run using another run's exact inputs and settings.")
    parser.add_argument("--snapshot-id", help="Use a price snapshot already present at this storage root.")
    parser.add_argument("--prepare-only", action="store_true", help="Save input and run metadata without running strategies.")
    parser.add_argument("--container-image", help="With --prepare-only, select a digest-pinned image for the jobs.")
    for name, value_type in (("seed", int), ("mc_paths", int), ("candidate_count", int), ("horizon_days", int),
                             ("start_date", str), ("end_date", str), ("initial_date", str)):
        parser.add_argument("--" + name.replace("_", "-"), type=value_type)
    parser.add_argument("--initial-capital", type=float)
    parser.add_argument("--gap-policy", choices=("carry", "raise"))
    args = parser.parse_args(argv)
    if args.container_image and not args.prepare_only:
        parser.error("--container-image selects jobs' image when using --prepare-only; actual runs detect their own image.")
    target = None
    if args.executor == "batch":
        from backtests.natgas.batch import get_batch_target, submit_dummy_run

        target = get_batch_target(args.batch_job_queue, args.batch_job_definition)
        if args.storage_root and args.storage_root.rstrip("/") != target["storage_root"]:
            parser.error("Batch storage must match the S3 root in its job definition; omit --storage-root to use it.")
        if args.container_image and args.container_image != target["container_image"]:
            parser.error("The selected image must match the Batch job definition.")
    storage_root = target["storage_root"] if target else args.storage_root or str(PROJECT_ROOT / "storage")
    store = ArtifactStore(storage_root)
    settings = {name: getattr(args, name) for name in (
        "seed", "mc_paths", "candidate_count", "horizon_days", "start_date", "end_date", "initial_date",
    ) if getattr(args, name) is not None}
    if args.run_id or args.repeat_run:
        if (settings or args.snapshot_id or args.initial_capital is not None or args.gap_policy
                or args.num_strategies is not None or args.container_image):
            parser.error("Existing runs use their saved settings. Use --strategy-index to select a job within the run.")
        previous_id = args.run_id or args.repeat_run
        manifest = store.read_json(f"{ARTIFACT_PREFIX}/runs/{previous_id}/run.json")
        if target and args.strategy_index is not None:
            parser.error("Submit the run's entire strategy list to Batch; create a new run to select one strategy.")
        if args.repeat_run:
            if target:
                if manifest["container_image"] != target["container_image"]:
                    parser.error("Repeat this run using its recorded Batch image, or create a new run.")
            else:
                _check_environment(manifest)
            selected = [args.strategy_index] if args.strategy_index is not None else manifest["strategy_indices"]
            manifest = prepare_dummy_run(
                store, snapshot_id=manifest["price_snapshot"]["sha256"], strategy_indices=selected,
                settings=manifest["dummy_settings"], initial_capital=manifest["backtest_settings"]["initial_capital"],
                gap_policy=manifest["backtest_settings"]["gap_policy"],
                container_image=target["container_image"] if target else None,
            )
    else:
        count = dummy.NUM_DUMMY_STRATEGIES if args.num_strategies is None else args.num_strategies
        if not 1 <= count <= 10_000:
            parser.error("--num-strategies must be between 1 and 10000.")
        indices = [args.strategy_index] if args.strategy_index is not None else range(count)
        manifest = prepare_dummy_run(
            store, strategy_indices=indices, snapshot_id=args.snapshot_id, settings=settings,
            initial_capital=INITIAL_CAPITAL if args.initial_capital is None else args.initial_capital,
            gap_policy=args.gap_policy or "carry",
            container_image=target["container_image"] if target else args.container_image,
        )
    run_id = manifest["run_id"]
    print(f"Dummy run: {run_id}\nArtifacts: {store.location(f'{ARTIFACT_PREFIX}/runs/{run_id}')}", flush=True)
    if not args.prepare_only:
        indices = [args.strategy_index] if args.strategy_index is not None else manifest["strategy_indices"]
        if target:
            submit_dummy_run(store, manifest, target)
        else:
            run_local_strategies(store.root, run_id, indices)
    return run_id


if __name__ == "__main__":
    main()
