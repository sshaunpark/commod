"""Identify the code and container image executing a run."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.request import urlopen


def pinned_image(image: str) -> str:
    """Accept a registry digest reference or an exact local Docker image ID."""
    if not re.fullmatch(r"(?:[^\s@]+@)?sha256:[0-9a-f]{64}", image):
        raise ValueError("Use an image pinned by digest: repository@sha256:... or a local sha256:... image ID.")
    return image


def execution_info(project_root: Path) -> dict:
    metadata_uri = os.environ.get("ECS_CONTAINER_METADATA_URI_V4")
    image = None
    manifest_digest = None
    commit = os.environ.get("COMMOD_GIT_COMMIT") or None
    dirty = None
    if metadata_uri:
        with urlopen(metadata_uri, timeout=5) as response:
            metadata = json.load(response)
        repository = metadata["Image"].split("@")[0]
        if ":" in repository.rsplit("/", 1)[-1]:
            repository = repository.rsplit(":", 1)[0]
        manifest_digest = metadata["ImageID"]
        # Preserve a pinned image index; ImageID can identify its platform manifest.
        image = pinned_image(metadata["Image"] if "@" in metadata["Image"]
                             else f"{repository}@{manifest_digest}")
        commit = metadata.get("Labels", {}).get("org.opencontainers.image.revision") or commit
    elif os.environ.get("COMMOD_CONTAINERIZED") == "1":
        image = os.environ.get("COMMOD_CONTAINER_IMAGE")
        if not image:
            raise ValueError("Pass COMMOD_CONTAINER_IMAGE with the exact image reference used by docker run.")
        image = pinned_image(image)
    elif shutil.which("git") and (project_root / ".git").exists():
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=project_root, capture_output=True, text=True, check=False,
        ).stdout.strip() or None
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=project_root, capture_output=True, text=True, check=True,
        )
        dirty = bool(status.stdout)
    return {
        "execution_mode": "container" if image else "local_python",
        "container_image": image,
        "image_manifest_digest": manifest_digest,
        "source": {"git_commit": commit, "git_dirty": dirty},
    }
