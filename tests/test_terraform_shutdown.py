"""Verify that shutdown preserves storage, restores source, and orders deletion."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from terraform import shutdown


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(shutdown, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(shutdown.shutil, "which", lambda name: "/tools/terraform")
    for stack in ("dash", "eks"):
        directory = tmp_path / "terraform" / stack
        directory.mkdir(parents=True)
        (directory / "terraform.tfstate").write_text(json.dumps({"resources": []}))
    return tmp_path


def set_resources(project, stack, resources):
    (project / "terraform" / stack / "terraform.tfstate").write_text(json.dumps({"resources": resources}))


@pytest.mark.parametrize("resource_type,actions", [
    ("aws_ebs_volume", ["delete"]),
    ("aws_eks_cluster", ["create"]),
    ("aws_eks_cluster", ["update"]),
    ("aws_eks_cluster", ["delete", "create"]),
    ("kubernetes_namespace_v1", ["delete"]),
])
def test_apply_refuses_unsafe_plan_before_any_deletion(project, monkeypatch, resource_type, actions):
    directory = project / "tmp/terraform-shutdown"
    directory.mkdir(parents=True)
    (directory / "pending.json").write_text('["eks"]')
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(stdout=json.dumps({"resource_changes": [{
            "address": "unexpected.resource", "mode": "managed", "type": resource_type,
            "change": {"actions": actions},
        }]}))

    monkeypatch.setattr(shutdown.subprocess, "run", run)
    with pytest.raises(SystemExit) as error:
        shutdown.main(["apply"])
    assert error.value.code == 2
    assert len(calls) == 1 and "apply" not in calls[0]


@pytest.mark.parametrize("interrupted", [False, True])
def test_failed_plan_restores_source_and_cannot_be_applied(project, monkeypatch, interrupted):
    set_resources(project, "dash", [{"mode": "managed", "type": "kubernetes_deployment_v1", "name": "dash"}])
    source = project / "terraform/dash/storage.tf"
    original = 'prevent_destroy = true\nprevent_destroy = true\n"Retain"\n'
    source.write_text(original)

    def run(command, **kwargs):
        assert source.read_text().count("prevent_destroy = false") == 2
        if interrupted:
            raise KeyboardInterrupt
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(shutdown.subprocess, "run", run)
    if interrupted:
        with pytest.raises(KeyboardInterrupt):
            shutdown.main(["plan"])
    else:
        assert shutdown.main(["plan"]) == 1
    assert source.read_text() == original
    assert not (project / "tmp/terraform-shutdown/pending.json").exists()


def test_already_stopped_makes_no_terraform_calls(project, monkeypatch):
    set_resources(project, "eks", [{"mode": "managed", "type": "aws_ebs_volume", "name": "storage"}])
    monkeypatch.setattr(shutdown.subprocess, "run", lambda *args, **kwargs: pytest.fail("No Terraform call needed"))
    assert shutdown.main(["plan"]) == 0
    assert shutdown.main(["apply"]) == 0


def test_old_noop_plan_cannot_claim_a_new_cluster_is_stopped(project, monkeypatch):
    monkeypatch.setattr(shutdown.subprocess, "run", lambda *args, **kwargs: pytest.fail("Reject stale plan first"))
    assert shutdown.main(["plan"]) == 0
    set_resources(project, "eks", [{"mode": "managed", "type": "aws_eks_cluster", "name": "commod"}])
    with pytest.raises(SystemExit) as error:
        shutdown.main(["apply"])
    assert error.value.code == 2


def test_eks_destroy_targets_exclude_the_data_disk(project, monkeypatch):
    set_resources(project, "eks", [
        {"mode": "managed", "type": "aws_ebs_volume", "name": "storage"},
        {"mode": "managed", "type": "aws_iam_role", "name": "node"},
    ])
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(stdout='{"resource_changes": []}')

    monkeypatch.setattr(shutdown.subprocess, "run", run)
    assert shutdown.main(["plan"]) == 0
    assert "-target=aws_iam_role.node" in calls[0]
    assert not any("-target=aws_ebs_volume" in argument for argument in calls[0])


def test_apply_destroys_dash_before_eks_and_records_progress(project, monkeypatch):
    directory = project / "tmp/terraform-shutdown"
    directory.mkdir(parents=True)
    manifest = directory / "pending.json"
    manifest.write_text('["dash", "eks"]')
    applied = []

    def run(command, **kwargs):
        if "apply" in command:
            applied.append(command[1])
            if len(applied) == 2:
                assert json.loads(manifest.read_text()) == ["eks"]
        return SimpleNamespace(stdout='{"resource_changes": []}')

    monkeypatch.setattr(shutdown.subprocess, "run", run)
    assert shutdown.main(["apply"]) == 0
    assert applied == ["-chdir=terraform/dash", "-chdir=terraform/eks"]
    assert json.loads(manifest.read_text()) == []
