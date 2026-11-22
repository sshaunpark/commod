"""Verify image identity from runtime metadata and exact local image references."""

from io import BytesIO
import json
from urllib.error import URLError

import pytest

from system import execution


IMAGE_DIGEST = "sha256:" + "a" * 64
IMAGE = "471112859197.dkr.ecr.us-east-1.amazonaws.com/commod@" + IMAGE_DIGEST


@pytest.fixture(autouse=True)
def clean_execution_environment(monkeypatch):
    for name in ("COMMOD_CONTAINERIZED", "COMMOD_CONTAINER_IMAGE", "COMMOD_GIT_COMMIT", "ECS_CONTAINER_METADATA_URI_V4"):
        monkeypatch.delenv(name, raising=False)


def test_local_python_cannot_claim_an_image_from_an_unrelated_environment_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMOD_CONTAINER_IMAGE", IMAGE)
    info = execution.execution_info(tmp_path)
    assert info["execution_mode"] == "local_python"
    assert info["container_image"] is None


@pytest.mark.parametrize("image", [IMAGE, IMAGE_DIGEST])
def test_local_container_records_its_exact_image(tmp_path, monkeypatch, image):
    monkeypatch.setenv("COMMOD_CONTAINERIZED", "1")
    monkeypatch.setenv("COMMOD_CONTAINER_IMAGE", image)
    monkeypatch.setenv("COMMOD_GIT_COMMIT", "build-commit")
    info = execution.execution_info(tmp_path)
    assert info["container_image"] == image and info["execution_mode"] == "container"
    assert info["source"]["git_commit"] == "build-commit"


@pytest.mark.parametrize("image", ["commod:local", "repository:latest", "sha256:short"])
def test_mutable_or_incomplete_image_references_are_rejected(tmp_path, monkeypatch, image):
    monkeypatch.setenv("COMMOD_CONTAINERIZED", "1")
    monkeypatch.setenv("COMMOD_CONTAINER_IMAGE", image)
    with pytest.raises(ValueError, match="pinned by digest"):
        execution.execution_info(tmp_path)


def test_container_requires_image_identity(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMOD_CONTAINERIZED", "1")
    with pytest.raises(ValueError, match="COMMOD_CONTAINER_IMAGE"):
        execution.execution_info(tmp_path)


@pytest.mark.parametrize("configured", [IMAGE, IMAGE.split("@")[0] + ":some-tag"])
def test_batch_metadata_records_the_observed_registry_digest(tmp_path, monkeypatch, configured):
    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://metadata/container")
    monkeypatch.setenv("COMMOD_CONTAINER_IMAGE", "an-unrelated-claim")
    def metadata(url, *, timeout):
        assert url == "http://metadata/container" and timeout == 5
        return BytesIO(json.dumps({"Image": configured, "ImageID": IMAGE_DIGEST,
                                  "Labels": {"org.opencontainers.image.revision": "actual-build-commit"}}).encode())
    monkeypatch.setattr(execution, "urlopen", metadata)
    info = execution.execution_info(tmp_path)
    assert info["container_image"] == IMAGE
    assert info["source"]["git_commit"] == "actual-build-commit"


def test_failed_runtime_metadata_is_not_silently_recorded_as_local_python(tmp_path, monkeypatch):
    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://metadata/container")
    def unavailable(*args, **kwargs):
        raise URLError("metadata unavailable")
    monkeypatch.setattr(execution, "urlopen", unavailable)
    with pytest.raises(URLError):
        execution.execution_info(tmp_path)


def test_pinned_image_index_keeps_its_reference_and_records_resolved_platform(tmp_path, monkeypatch):
    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://metadata/container")
    resolved = "sha256:" + "b" * 64
    monkeypatch.setattr(execution, "urlopen", lambda *args, **kwargs: BytesIO(
        json.dumps({"Image": IMAGE, "ImageID": resolved}).encode(),
    ))
    info = execution.execution_info(tmp_path)
    assert info["container_image"] == IMAGE
    assert info["image_manifest_digest"] == resolved
