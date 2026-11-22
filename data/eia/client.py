"""Shared EIA pagination, source-value parsing, and credential redaction."""

import json
import math
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from dotenv import dotenv_values


_MISSING_VALUES = {"", "-", "--", "NA", "N/A", "(NA)", "W", "(W)", "NM", "(NM)", "(S)"}


def read_capture(raw_data: bytes):
    """Read observations from archived EIA response pages."""
    for page in json.loads(raw_data)["pages"]:
        page = json.loads(page) if isinstance(page, str) else page
        yield from page["response"]["data"]


def _redact_credentials(value, api_key):
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if key.lower().replace("-", "_") in {"api_key", "apikey"}
            else _redact_credentials(item, api_key)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_credentials(item, api_key) for item in value]
    return value.replace(api_key, "[REDACTED]") if isinstance(value, str) else value


def _numeric_value(value):
    if value is None or isinstance(value, str) and value.strip().upper() in _MISSING_VALUES:
        return None
    if isinstance(value, bool):
        raise ValueError("EIA returned a boolean instead of a numeric value.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("EIA returned a nonfinite value.")
    return number


def download_series(config, *, frequency, open_url):
    api_key = (os.environ.get("EIA_API_KEY") or config.get("api_key")
               or dotenv_values(Path(__file__).resolve().parents[2] / ".env", interpolate=False).get("EIA_API_KEY"))
    if not api_key or api_key.strip() in {"", "REPLACE_WITH_API_KEY"}:
        raise ValueError("Set EIA_API_KEY in the environment or the local .env file.")
    page_size = config["page_size"]
    if not 1 <= page_size <= 5000:
        raise ValueError("The EIA page size must be from 1 to 5000.")
    pages = []
    offset, expected_total, last_key = 0, None, None
    while expected_total is None or offset < expected_total:
        params = [
            ("api_key", api_key), ("frequency", frequency), ("data[0]", "value"),
            ("start", str(config["start_date"])),
            ("sort[0][column]", "period"), ("sort[0][direction]", "asc"),
            ("sort[1][column]", "series"), ("sort[1][direction]", "asc"),
            ("offset", offset), ("length", page_size),
            *[("facets[series][]", series) for series in config["series"]],
        ]
        if config.get("end_date") is not None:
            params.append(("end", str(config["end_date"])))
        request = Request(
            config["source_url"] + "?" + urlencode(params),
            headers={"Accept": "application/json", "User-Agent": "commod/0.1.0"},
        )
        # Request URLs contain the API key; keep them out of exception messages.
        try:
            with open_url(request, timeout=120) as response:
                page_text = response.read().decode("utf-8")
        except HTTPError as error:
            raise RuntimeError(f"EIA request failed (HTTP {error.code}).") from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError("EIA request failed; check connectivity and retry.") from None
        page = json.loads(page_text)
        response = page["response"]
        rows, total = response["data"], int(response["total"])
        if response.get("frequency", frequency) != frequency:
            raise ValueError("EIA returned an unexpected observation frequency.")
        if expected_total is None:
            expected_total = total
            if total <= 0:
                raise ValueError("EIA returned no observations.")
        if total != expected_total:
            raise ValueError("EIA observation count changed during pagination; retry the capture.")
        if len(rows) != min(page_size, expected_total - offset):
            raise ValueError("EIA returned an incomplete page.")
        for row in rows:
            key = (row["period"], row["series"])
            if last_key is not None and key <= last_key:
                raise ValueError("EIA observations must be unique and ordered by date and series.")
            last_key = key
        sanitized = _redact_credentials(page, api_key)
        # Keep exact source text unless it contains an echoed credential.
        pages.append(page_text if sanitized == page else json.dumps(sanitized, sort_keys=True, separators=(",", ":")))
        offset += len(rows)
    return json.dumps({"pages": pages}, sort_keys=True, separators=(",", ":")).encode("utf-8")
