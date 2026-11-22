"""Exercise actual artifact bytes with local files and an in-memory S3 service."""

from io import BytesIO
from types import SimpleNamespace

import boto3
from botocore.exceptions import ClientError
import pandas as pd
import pytest

from system.artifacts import ArtifactStore


class MemoryS3:
    def __init__(self):
        self.objects = {}

    def head_object(self, *, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {}

    def get_object(self, *, Bucket, Key):
        return {"Body": BytesIO(self.objects[Bucket, Key])}

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch):
        assert IfNoneMatch == "*"
        if (Bucket, Key) in self.objects:
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        self.objects[Bucket, Key] = Body

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"

        def paginate(*, Bucket, Prefix):
            keys = sorted(key for bucket, key in self.objects if bucket == Bucket and key.startswith(Prefix))
            for offset in range(0, len(keys), 500):
                yield {"Contents": [{"Key": key} for key in keys[offset:offset + 500]]}

        return SimpleNamespace(paginate=paginate)


@pytest.fixture(params=["local", "s3"])
def artifacts(request, tmp_path, monkeypatch):
    client = MemoryS3()
    monkeypatch.setattr(boto3, "client", lambda service: client)
    root = tmp_path if request.param == "local" else "s3://test-bucket/experiments"
    return ArtifactStore(root)


def test_artifacts_roundtrip_identically_and_refuse_overwrites(artifacts):
    data = pd.DataFrame({"trade_date": pd.to_datetime(["2020-01-02"]), "value": [2.5]})
    content = data.to_parquet(index=False)
    artifacts.write("prices/snapshot.parquet", content)
    artifacts.write("prices/snapshot.parquet", content)
    pd.testing.assert_frame_equal(artifacts.read_parquet("prices/snapshot.parquet"), data)
    artifacts.write_json("run/parameters.json", {"dummy": True, "seed": 42})
    assert artifacts.read_json("run/parameters.json") == {"dummy": True, "seed": 42}
    assert artifacts.exists("prices/snapshot.parquet")
    assert not artifacts.exists("missing.parquet")
    with pytest.raises(FileExistsError):
        artifacts.write("prices/snapshot.parquet", b"changed")
    assert artifacts.read("prices/snapshot.parquet") == content
    if artifacts.client:
        assert ("test-bucket", "experiments/prices/snapshot.parquet") in artifacts.client.objects


def test_local_artifacts_never_initialize_aws(tmp_path, monkeypatch):
    monkeypatch.setattr(boto3, "client", lambda *args: pytest.fail("Local runs must not initialize AWS"))
    ArtifactStore(tmp_path).write_json("run.json", {"dummy": True})


def test_listing_files_respects_the_storage_root_and_directory(artifacts):
    artifacts.write("runs/one/run.json", b"{}")
    artifacts.write("runs/one/dummy_00001/result.json", b"{}")
    artifacts.write("runs/two/run.json", b"{}")
    artifacts.write("prices/snapshot.parquet", b"prices")
    assert artifacts.list_files("runs/one") == [
        "runs/one/dummy_00001/result.json", "runs/one/run.json",
    ]
    assert artifacts.list_files("missing") == []


def test_s3_permission_errors_are_not_treated_as_missing_objects(monkeypatch):
    class Denied:
        def head_object(self, **kwargs):
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")
    monkeypatch.setattr(boto3, "client", lambda *args: Denied())
    with pytest.raises(ClientError, match="AccessDenied"):
        ArtifactStore("s3://test-bucket").exists("run.json")
