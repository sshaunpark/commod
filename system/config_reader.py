"""Read repository settings without creating any runtime storage."""

from pathlib import Path
from typing import Any

import yaml


_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_CONFIG_PATH = Path(__file__).with_name("global_config.yaml")


def read_config(config_path: str | Path = _DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Resolve configured storage paths relative to the repository root."""
    with Path(config_path).open(encoding="utf-8") as stream:
        config = yaml.safe_load(stream)
    if not isinstance(config, dict):
        raise ValueError("Global configuration must be a YAML mapping.")
    for name in ("RAW_DATA_DIR", "DB_PATH", "CACHE_DIR"):
        value = config.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a nonempty path string.")
        path = Path(value).expanduser()
        config[name] = (path if path.is_absolute() else _PROJECT_ROOT / path).resolve()
    return config
