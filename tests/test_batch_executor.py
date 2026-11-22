"""Verify Batch requests and child execution without submitting any AWS jobs."""

import boto3
from botocore.stub import ANY, Stubber
import pytest

from backtests.natgas import batch, run_dummy as runner
from system.artifacts import ArtifactStore
from tests.test_artifacts import MemoryS3
from tests.test_dummy_runs import dummy_run_prices, FAST_SETTINGS


IMAGE = "471112859197.dkr.ecr.us-east-1.amazonaws.com/commod@sha256:" + "a" * 64
DEFINITION = "arn:aws:batch:us-east-1:471112859197:job-definition/commod-dummy-backtests:3"
QUEUE = "commod-dummy-backtests"
ROOT = "s3://test-backtest-artifacts"


@pytest.fixture
def aws_client():
    return boto3.client("batch", region_name="us-east-1", aws_access_key_id="test-only",
                        aws_secret_access_key="test-only")


@pytest.fixture
def store(aws_client, monkeypatch):
    memory = MemoryS3()
    monkeypatch.setattr(boto3, "client", lambda service: aws_client if service == "batch" else memory)
    return ArtifactStore(ROOT)


def target():
    return {"job_queue": QUEUE, "job_definition": DEFINITION, "container_image": IMAGE, "storage_root": ROOT}


def definition(revision):
    return {"jobDefinitionName": QUEUE, "jobDefinitionArn": DEFINITION.rsplit(":", 1)[0] + f":{revision}",
            "revision": revision, "type": "container", "status": "ACTIVE",
            "containerProperties": {"image": IMAGE,
                                    "environment": [{"name": "COMMOD_STORAGE_ROOT", "value": ROOT}]}}


def test_target_selects_and_pins_the_latest_active_definition(aws_client):
    with Stubber(aws_client) as stub:
        stub.add_response("describe_job_definitions", {"jobDefinitions": [definition(1)], "nextToken": "next-page"},
                          {"jobDefinitionName": QUEUE, "status": "ACTIVE"})
        stub.add_response("describe_job_definitions", {"jobDefinitions": [definition(3)]},
                          {"jobDefinitionName": QUEUE, "status": "ACTIVE", "nextToken": "next-page"})
        assert batch.get_batch_target(client=aws_client) == target()


@pytest.mark.parametrize("indices", [[7], [7, 2, 9], range(10_000)], ids=["single", "array", "max-array"])
def test_submission_uses_one_array_and_reuses_its_receipt(store, aws_client, dummy_run_prices, indices):
    manifest = runner.prepare_dummy_run(store, dummy_run_prices, strategy_indices=indices,
                                        settings=FAST_SETTINGS, container_image=IMAGE)
    request = {"jobName": f"dummy-{manifest['run_id']}", "jobQueue": QUEUE,
               "jobDefinition": DEFINITION, "parameters": {"run_id": manifest["run_id"]}}
    if len(indices) > 1:
        request["arrayProperties"] = {"size": len(indices)}
    with Stubber(aws_client) as stub:
        stub.add_response("submit_job", {"jobName": request["jobName"], "jobId": "test-job-id"}, request)
        receipt = batch.submit_dummy_run(store, manifest, target(), client=aws_client)
        assert receipt["strategy_count"] == len(indices)
        assert receipt["container_image"] == IMAGE
        assert batch.submit_dummy_run(store, manifest, target(), client=aws_client) == receipt
        with pytest.raises(ValueError, match="already submitted to a different Batch target"):
            batch.submit_dummy_run(store, manifest, {**target(), "job_queue": "another-queue"}, client=aws_client)
        stub.assert_no_pending_responses()


@pytest.mark.parametrize("changed_target", [
    {"container_image": IMAGE.rsplit(":", 1)[0] + ":" + "b" * 64},
    {"storage_root": "s3://another-backtest-bucket"},
])
def test_mismatched_run_cannot_submit_jobs(store, aws_client, dummy_run_prices, changed_target):
    manifest = runner.prepare_dummy_run(store, dummy_run_prices, strategy_indices=[0],
                                        settings=FAST_SETTINGS, container_image=IMAGE)
    with Stubber(aws_client), pytest.raises(ValueError, match="must match the Batch job definition"):
        batch.submit_dummy_run(store, manifest, {**target(), **changed_target}, client=aws_client)


def test_batch_worker_maps_array_slot_to_saved_strategy_and_runs_real_calculation(store, dummy_run_prices, monkeypatch):
    manifest = runner.prepare_dummy_run(store, dummy_run_prices, strategy_indices=[7, 2],
                                        settings=FAST_SETTINGS, container_image=IMAGE)
    monkeypatch.setenv("AWS_BATCH_JOB_ARRAY_INDEX", "1")
    monkeypatch.setattr(runner, "execution_info", lambda root: {
        "execution_mode": "container", "container_image": IMAGE,
        "source": {"git_commit": "image-commit", "git_dirty": None},
    })
    monkeypatch.setattr(runner, "get_prices", lambda: pytest.fail("A Batch worker must not use SQLite"))
    result = batch.run_batch_worker(ROOT, manifest["run_id"])
    assert result["strategy_index"] == 2 and result["dummy_strategy_id"] == "dummy_00003"
    assert result["container_image"] == IMAGE and result["return_rows"] == 7


def test_prepare_only_cannot_submit_a_batch_job(store, dummy_run_prices, monkeypatch):
    monkeypatch.setattr(batch, "get_batch_target", lambda *args: target())
    monkeypatch.setattr(batch, "submit_dummy_run", lambda *args: pytest.fail("Preparation must not submit jobs"))
    monkeypatch.setattr(runner, "get_prices", lambda: dummy_run_prices)
    run_id = runner.main(["--executor", "batch", "--prepare-only", "--num-strategies", "2"])
    assert store.read_json(f"backtests/natgas/runs/{run_id}/run.json")["container_image"] == IMAGE
    assert not store.exists(f"backtests/natgas/runs/{run_id}/batch.json")


def test_worker_cannot_default_to_first_strategy_of_a_multi_strategy_run(store, dummy_run_prices, monkeypatch):
    manifest = runner.prepare_dummy_run(store, dummy_run_prices, strategy_indices=[0, 1], settings=FAST_SETTINGS)
    monkeypatch.delenv("AWS_BATCH_JOB_ARRAY_INDEX", raising=False)
    with pytest.raises(KeyError, match="AWS_BATCH_JOB_ARRAY_INDEX"):
        batch.run_batch_worker(ROOT, manifest["run_id"])


def test_batch_cli_stages_inputs_and_submits_without_starting_local_workers(store, aws_client, dummy_run_prices, monkeypatch):
    monkeypatch.setattr(runner, "get_prices", lambda: dummy_run_prices)
    monkeypatch.setattr(runner, "run_local_strategies", lambda *args: pytest.fail("Batch must not execute locally"))
    with Stubber(aws_client) as stub:
        stub.add_response("describe_job_definitions", {"jobDefinitions": [definition(3)]},
                          {"jobDefinitionName": QUEUE, "status": "ACTIVE"})
        stub.add_response("submit_job", {"jobName": "dummy-cli-test", "jobId": "cli-test-job"}, {
            "jobName": ANY, "jobQueue": QUEUE, "jobDefinition": DEFINITION,
            "parameters": {"run_id": ANY}, "arrayProperties": {"size": 3},
        })
        run_id = runner.main(["--executor", "batch", "--num-strategies", "3"])
        assert store.read_json(f"backtests/natgas/runs/{run_id}/batch.json")["job_id"] == "cli-test-job"
        assert not store.exists(f"backtests/natgas/runs/{run_id}/dummy_00001/result.json")
        stub.assert_no_pending_responses()
