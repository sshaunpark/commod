"""Shared filesystem cache for the dashboard."""

from pathlib import Path

from flask_caching import Cache

from system.config_reader import read_config


cache = Cache()


def init_cache(server, cache_dir=None):
    directory = Path(cache_dir) if cache_dir is not None else read_config()["CACHE_DIR"] / "dash_app"
    cache.init_app(server, config={
        "CACHE_TYPE": "FileSystemCache", "CACHE_DIR": str(directory),
        "CACHE_DEFAULT_TIMEOUT": 0, "CACHE_THRESHOLD": 512,
    })
