"""Infrastructure shutdown retains the data disk and never manages Kubernetes."""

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


def test_requires_handoff_before_shutdown(project, monkeypatch):
    set_resources(project, "dash", [{"mode": "managed", "type": "kubernetes_deployment_v1", "name": "dash"}])
    monkeypatch.setattr(shutdown.subprocess, "run", lambda *args, **kwargs: pytest.fail("Handoff required first"))
    with pytest.raises(SystemExit):
        shutdown.main(["plan"])


def test_failed_plan_cannot_be_applied(project, monkeypatch):
    set_resources(project, "eks", [{"mode": "managed", "type": "aws_iam_role", "name": "node"}])

    def run(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(shutdown.subprocess, "run", run)
    assert shutdown.main(["plan"]) == 1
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
    with pytest.raises(SystemExit):
        shutdown.main(["apply"])


def test_destroy_targets_only_aws_and_excludes_the_data_disk(project, monkeypatch):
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
    assert all(command[1] == "-chdir=terraform/eks" for command in calls)
    assert shutdown.main(["apply"]) == 0
    assert json.loads((project / "tmp/terraform-shutdown/pending.json").read_text()) == []


def test_rejects_old_mixed_kubernetes_shutdown_plan(project, monkeypatch):
    directory = project / "tmp/terraform-shutdown"
    directory.mkdir(parents=True)
    (directory / "pending.json").write_text('["dash", "eks"]')
    monkeypatch.setattr(shutdown.subprocess, "run", lambda *args, **kwargs: pytest.fail("Reject old mixed plan"))
    with pytest.raises(SystemExit):
        shutdown.main(["apply"])
