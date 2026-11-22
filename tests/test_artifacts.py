"""Exercise actual artifact bytes with local files and an in-memory S3 service."""

from io import BytesIO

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


def test_s3_permission_errors_are_not_treated_as_missing_objects(monkeypatch):
    class Denied:
        def head_object(self, **kwargs):
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")
    monkeypatch.setattr(boto3, "client", lambda *args: Denied())
    with pytest.raises(ClientError, match="AccessDenied"):
        ArtifactStore("s3://test-bucket").exists("run.json")
