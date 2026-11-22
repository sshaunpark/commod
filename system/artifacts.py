"""Read and write the same artifact layout on local disk or S3."""

from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import pandas as pd


class ArtifactStore:
    def __init__(self, root: str | Path):
        self.root = str(root).rstrip("/")
        if self.root.startswith("s3://"):
            import boto3

            location = urlsplit(self.root)
            self.bucket = location.netloc
            self.prefix = location.path.strip("/")
            self.client = boto3.client("s3")
        else:
            self.root = str(Path(root).expanduser().resolve())
            self.client = None

    def _key(self, name):
        return "/".join(part for part in (self.prefix, name) if part)

    def location(self, name):
        return f"{self.root}/{name}"

    def list_files(self, directory):
        """List files below a directory, relative to this storage root."""
        if self.client is None:
            root = Path(self.root)
            return sorted(path.relative_to(root).as_posix()
                          for path in (root / directory).rglob("*") if path.is_file())
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=self._key(directory.rstrip("/") + "/"),
        )
        offset = len(self.prefix) + 1 if self.prefix else 0
        return [item["Key"][offset:] for page in pages for item in page.get("Contents", [])
                if not item["Key"].endswith("/")]

    def read(self, name) -> bytes:
        if self.client is None:
            return (Path(self.root) / name).read_bytes()
        return self.client.get_object(Bucket=self.bucket, Key=self._key(name))["Body"].read()

    def exists(self, name) -> bool:
        if self.client is None:
            return (Path(self.root) / name).is_file()
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(name))
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    def write(self, name, content: bytes):
        """Create an immutable file; identical retries are harmless."""
        if self.client is None:
            path = Path(self.root) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                stream.write(content)
                temporary = Path(stream.name)
            try:
                os.link(temporary, path)
                return
            except FileExistsError:
                pass
            finally:
                temporary.unlink()
        else:
            from botocore.exceptions import ClientError

            try:
                self.client.put_object(Bucket=self.bucket, Key=self._key(name), Body=content, IfNoneMatch="*")
                return
            except ClientError as error:
                if error.response["Error"]["Code"] != "PreconditionFailed":
                    raise
        if self.read(name) != content:
            raise FileExistsError(f"Artifact already exists with different contents: {self.location(name)}")

    def read_json(self, name):
        return json.loads(self.read(name))

    def write_json(self, name, value):
        self.write(name, (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode())

    def read_parquet(self, name):
        return pd.read_parquet(BytesIO(self.read(name)))
