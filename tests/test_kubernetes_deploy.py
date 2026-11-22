"""Exercise deployment ordering and real Kustomize rendering without AWS writes."""

import json
from pathlib import Path
import shutil
import sqlite3
import subprocess

import pytest
import yaml
import boto3

from kubernetes.dash import deploy


IMAGE = "471112859197.dkr.ecr.us-east-1.amazonaws.com/commod@sha256:" + "a" * 64


@pytest.fixture
def settings():
    return {
        "namespace": "commod", "project_name": "commod", "cluster_name": "commod",
        "aws_region": "us-east-1", "aws_account_id": "471112859197",
        "seed_service_account": "commod-storage-seed",
        "storage_volume_id": "vol-test", "storage_size_gib": 10, "storage_zone": "us-east-1a",
        "backtest_storage_root": "s3://test-bucket", "dash_node_port": 30050,
        "dash_hostname": "dash.example.invalid", "eia_api_key_secret_arn": "arn:example:secret:eia",
    }


@pytest.fixture
def runner(tmp_path, monkeypatch, settings):
    monkeypatch.setattr(deploy, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(deploy, "GENERATED", tmp_path / "generated")
    monkeypatch.setattr(deploy, "infrastructure", lambda: settings)
    calls = []

    def run(*command, capture=False):
        command = tuple(map(str, command))
        calls.append(command)
        if "kustomize" in command:
            return "# rendered manifest\n"
        if "get" in command and "job/storage-seed" in command:
            return json.dumps({"metadata": {"uid": "actual-job-uid"}})
        return ""

    monkeypatch.setattr(deploy, "run", run)
    return calls


def test_deploy_reuses_existing_job_and_real_uid(runner, monkeypatch):
    monkeypatch.setattr(deploy, "latest_image", lambda settings: IMAGE)
    assert deploy.main([]) == 0
    assert not any("terraform" in command for command in runner)
    assert not any("delete" in command for command in runner)
    applies = [command for command in runner if "apply" in command]
    assert [Path(command[-1]).name for command in applies] == ["storage.yaml", "dash.yaml"]
    wait = next(i for i, command in enumerate(runner) if "wait" in command)
    release = next(i for i, command in enumerate(runner) if "apply" in command and command[-1].endswith("dash.yaml"))
    assert wait < release
    overlay = yaml.safe_load((deploy.GENERATED / "dash/kustomization.yaml").read_text())
    patch = yaml.safe_load(overlay["patches"][0]["patch"])
    env = patch["spec"]["template"]["spec"]["initContainers"][0]["env"]
    assert {e["name"]: e["value"] for e in env}["SNAPSHOT_KEY"] == "dash/database/actual-job-uid.db"
    assert "rollout" in runner[-1] and "status" in runner[-1]
    assert all("--context" in c for c in runner if c[0] == "kubectl" and "kustomize" not in c)


@pytest.mark.parametrize("refresh", [False, True])
def test_seed_creation_and_explicit_refresh(runner, monkeypatch, refresh):
    original = deploy.run

    def run(*command, capture=False):
        result = original(*command, capture=capture)
        if "--ignore-not-found" in command and "get" in command:
            return ""
        return result

    monkeypatch.setattr(deploy, "run", run)
    deploy.main(["--image", IMAGE, *(["--refresh-data"] if refresh else [])])
    applies = [Path(c[-1]).name for c in runner if "apply" in c]
    assert applies == ["storage.yaml", "seed.yaml", "dash.yaml"]
    deletes = [c for c in runner if "delete" in c]
    assert len(deletes) == int(refresh)
    if refresh:
        assert "--cascade=foreground" in deletes[0] and "--wait=true" in deletes[0]


def test_failed_seed_wait_does_not_deploy_dash(runner, monkeypatch):
    original = deploy.run

    def run(*command, capture=False):
        if "wait" in command:
            raise subprocess.CalledProcessError(1, command)
        return original(*command, capture=capture)

    monkeypatch.setattr(deploy, "run", run)
    with pytest.raises(subprocess.CalledProcessError):
        deploy.main(["--image", IMAGE])
    assert not any("apply" in c and c[-1].endswith("dash.yaml") for c in runner)


def test_render_only_never_changes_cluster_or_kubeconfig(runner):
    assert deploy.main(["--image", IMAGE, "--render-only", "--snapshot-id", "seed-uid"]) == 0
    assert all(command[:2] == ("kubectl", "kustomize") for command in runner)


def test_handoff_required_before_cluster_changes(runner):
    state = deploy.PROJECT_ROOT / "terraform/dash/terraform.tfstate"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"resources": [{"mode": "managed"}]}))
    with pytest.raises(ValueError, match="one-time handoff"):
        deploy.main(["--image", IMAGE])
    assert runner == []


def test_rendered_manifests_preserve_storage_and_rollback_settings(tmp_path, monkeypatch, settings):
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        pytest.skip("kubectl required for the offline Kustomize integration check")
    monkeypatch.setattr(deploy, "GENERATED", tmp_path)

    def render(phase, uid="seed-uid"):
        directory = deploy.overlay(phase, settings, IMAGE, uid)
        output = subprocess.check_output([kubectl, "kustomize", str(directory)], text=True)
        return {item["kind"]: item for item in yaml.safe_load_all(output)}

    storage = render("storage")
    volume = storage["PersistentVolume"]["spec"]
    assert volume["csi"]["volumeHandle"] == "vol-test"
    assert volume["persistentVolumeReclaimPolicy"] == "Retain"
    assert storage["PersistentVolumeClaim"]["spec"]["volumeName"] == "commod-storage"
    seed = render("seed")["Job"]["spec"]["template"]["spec"]
    assert seed["containers"][0]["image"] == IMAGE
    env = {e["name"]: e for e in seed["containers"][0]["env"]}
    assert env["SNAPSHOT_ID"]["valueFrom"]["fieldRef"]["fieldPath"].endswith("controller-uid']")
    assert "EIA_API_KEY" not in env
    first, second = render("dash"), render("dash", "another-seed-uid")
    spec = first["Deployment"]["spec"]
    assert spec["replicas"] == 3 and spec["revisionHistoryLimit"] == 10
    pod = spec["template"]["spec"]
    for container in [*pod["containers"], *pod["initContainers"]]:
        assert container["image"] == IMAGE
    env = {e["name"]: e["value"] for e in pod["initContainers"][0]["env"]}
    assert env["SNAPSHOT_KEY"] == "dash/database/seed-uid.db"
    assert spec["template"] != second["Deployment"]["spec"]["template"]
    assert pod["containers"][0]["volumeMounts"][0]["readOnly"]
    assert first["Service"]["spec"]["ports"][0]["nodePort"] == settings["dash_node_port"]


def test_retirement_has_only_non_destructive_removals():
    directory = Path(__file__).resolve().parents[1] / "terraform/dash"
    source = "\n".join(path.read_text() for path in directory.glob("*.tf"))
    assert source.count("destroy = false") == 9
    assert 'resource "' not in source


def test_snapshot_handoff_includes_committed_wal_data_and_independent_caches(tmp_path, monkeypatch):
    from system import config_reader

    source_path = tmp_path / "source.db"
    objects = {}

    class S3:
        def upload_file(self, source, bucket, key):
            objects[bucket, key] = Path(source).read_bytes()

        def download_file(self, bucket, key, destination):
            Path(destination).write_bytes(objects[bucket, key])

    monkeypatch.setattr(boto3, "client", lambda *args: S3())
    monkeypatch.setenv("SNAPSHOT_BUCKET", "test-bucket")
    monkeypatch.setenv("SNAPSHOT_ID", "seed-uid")
    monkeypatch.setenv("SNAPSHOT_KEY", "dash/database/seed-uid.db")
    seed = yaml.safe_load((deploy.BASE / "seed/job.yaml").read_text())
    shell = seed["spec"]["template"]["spec"]["containers"][0]["args"][0]
    publish = shell.split("python - <<'PY'\n")[1].rsplit("\nPY", 1)[0]
    publish = publish.replace("/tmp/dashboard.db", str(tmp_path / "snapshot.db"))
    app = yaml.safe_load((deploy.BASE / "dash/deployment.yaml").read_text())
    download = app["spec"]["template"]["spec"]["initContainers"][0]["args"][0]
    source = sqlite3.connect(source_path)
    try:
        source.execute("PRAGMA journal_mode=WAL")
        source.execute("CREATE TABLE sample(value INTEGER)")
        source.execute("INSERT INTO sample VALUES (42)")
        source.commit()
        monkeypatch.setattr(config_reader, "read_config", lambda: {"DB_PATH": source_path})
        exec(publish, {})
        for replica in (1, 2):
            destination = tmp_path / str(replica) / "db/main.db"
            cache = tmp_path / str(replica) / "cache"
            monkeypatch.setattr(config_reader, "read_config", lambda: {"DB_PATH": destination, "CACHE_DIR": cache})
            exec(download, {})
            with sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True) as connection:
                assert connection.execute("SELECT value FROM sample").fetchone() == (42,)
                assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
            assert cache.is_dir()
        assert (tmp_path / "1/db/main.db").read_bytes() == (tmp_path / "2/db/main.db").read_bytes()
    finally:
        source.close()
