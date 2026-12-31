"""Tiny REST client for reading trips from an ERP API and pushing summaries.

Standard library only on purpose: this runs on whatever machine is free,
including a small VM where installing packages is a hassle. Retries cover
the usual 502/503 blips from an ERP gateway; 4xx responses fail fast
because retrying a bad payload just makes noise in the logs.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass
class ApiResult:
    status: int
    body: str
    attempts: int


class ApiError(RuntimeError):
    pass


def post_json(
    url: str,
    payload: dict,
    token: str | None = None,
    timeout: float = 15.0,
    retries: int = 3,
    backoff_seconds: float = 1.0,
    dry_run: bool = False,
) -> ApiResult:
    body = json.dumps(payload).encode("utf-8")
    if dry_run:
        return ApiResult(status=0, body=body.decode("utf-8"), attempts=0)

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return ApiResult(
                    status=response.status,
                    body=response.read().decode("utf-8", "replace"),
                    attempts=attempt,
                )
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            if exc.code < 500:
                raise ApiError(f"POST {url} failed with {exc.code}: {text[:300]}") from exc
            last_error = ApiError(f"POST {url} failed with {exc.code}: {text[:300]}")
        except urllib.error.URLError as exc:
            last_error = exc
        if attempt < retries:
            time.sleep(backoff_seconds * attempt)

    raise ApiError(f"POST {url} failed after {retries} attempts: {last_error}")


def fetch_json(
    url: str,
    token: str | None = None,
    timeout: float = 15.0,
    retries: int = 3,
    backoff_seconds: float = 1.0,
):
    """GET ``url`` and return the parsed JSON body.

    Same retry contract as :func:`post_json`: 5xx responses and network
    errors are retried, 4xx responses fail fast, and a body that is not
    valid JSON is an error rather than an empty result — a report built
    from a silently empty fetch would look like a day with no trips.
    """
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                text = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            if exc.code < 500:
                raise ApiError(f"GET {url} failed with {exc.code}: {text[:300]}") from exc
            last_error = ApiError(f"GET {url} failed with {exc.code}: {text[:300]}")
        except urllib.error.URLError as exc:
            last_error = exc
        else:
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                raise ApiError(f"GET {url} did not return valid JSON: {exc}") from exc
        if attempt < retries:
            time.sleep(backoff_seconds * attempt)

    raise ApiError(f"GET {url} failed after {retries} attempts: {last_error}")
