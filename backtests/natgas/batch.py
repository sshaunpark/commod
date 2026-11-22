"""Submit dummy experiments to AWS Batch, or execute one array-job child."""

import argparse
from datetime import datetime, timezone
import os

import boto3

from system.artifacts import ArtifactStore


DEFAULT_BATCH_NAME = "commod-dummy-backtests"


def get_batch_target(job_queue=DEFAULT_BATCH_NAME, job_definition=DEFAULT_BATCH_NAME, *, client=None):
    """Read the image and storage settings from our Terraform-managed job definition."""
    client = client or boto3.client("batch")
    if ":" in job_definition:
        query = {"jobDefinitions": [job_definition], "status": "ACTIVE"}
    else:
        query = {"jobDefinitionName": job_definition, "status": "ACTIVE"}
    pages = client.get_paginator("describe_job_definitions").paginate(**query)
    definitions = pages.build_full_result()["jobDefinitions"]
    definition = max(definitions, key=lambda item: item["revision"])
    properties = definition["containerProperties"]
    environment = {item["name"]: item["value"] for item in properties["environment"]}
    return {
        "job_queue": job_queue,
        "job_definition": definition["jobDefinitionArn"],
        "container_image": properties["image"],
        "storage_root": environment["COMMOD_STORAGE_ROOT"].rstrip("/"),
    }


def submit_dummy_run(store, manifest, target, *, client=None):
    """Submit one array (or one ordinary job) and save its submission receipt."""
    if (store.root != target["storage_root"]
            or manifest["container_image"] != target["container_image"]):
        raise ValueError("The run's storage root and image must match the Batch job definition.")
    receipt_path = f"backtests/natgas/runs/{manifest['run_id']}/batch.json"
    if store.exists(receipt_path):
        receipt = store.read_json(receipt_path)
        if receipt["job_definition"] != target["job_definition"] or receipt["job_queue"] != target["job_queue"]:
            raise ValueError("This run was already submitted to a different Batch target. Create a new run.")
        print(f"Already submitted: {receipt['job_id']}", flush=True)
        return receipt

    count = len(manifest["strategy_indices"])
    request = {
        "jobName": f"dummy-{manifest['run_id']}",
        "jobQueue": target["job_queue"],
        "jobDefinition": target["job_definition"],
        "parameters": {"run_id": manifest["run_id"]},
    }
    if count > 1:
        request["arrayProperties"] = {"size": count}
    client = client or boto3.client("batch")
    response = client.submit_job(**request)
    print(f"Submitted {count} dummy strategies: {response['jobId']}", flush=True)

    receipt = {
        "executor": "batch",
        "run_id": manifest["run_id"],
        "job_id": response["jobId"],
        "job_name": response["jobName"],
        "submitted_at": datetime.now(timezone.utc).isoformat(),
        "strategy_count": count,
        **target,
    }
    store.write_json(receipt_path, receipt)
    return receipt


def run_batch_worker(storage_root, run_id):
    from backtests.natgas.run_dummy import run_dummy_strategy

    store = ArtifactStore(storage_root)
    manifest = store.read_json(f"backtests/natgas/runs/{run_id}/run.json")
    indices = manifest["strategy_indices"]
    slot = int(os.environ["AWS_BATCH_JOB_ARRAY_INDEX"]) if len(indices) > 1 else 0
    return run_dummy_strategy(store, run_id, indices[slot])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("worker",))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--storage-root", default=os.environ.get("COMMOD_STORAGE_ROOT"))
    args = parser.parse_args(argv)
    if not args.storage_root:
        parser.error("Supply --storage-root or COMMOD_STORAGE_ROOT.")
    return run_batch_worker(args.storage_root, args.run_id)


if __name__ == "__main__":
    main()
