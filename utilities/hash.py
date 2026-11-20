"""Content hashing for raw download provenance."""

from hashlib import sha256


def compute_hash(data: bytes | str) -> str:
    """Return a SHA-256 hex digest, encoding text as UTF-8."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, bytes):
        raise TypeError("compute_hash accepts bytes or text.")
    return sha256(data).hexdigest()
