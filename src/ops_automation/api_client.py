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
import urllib.parse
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


# An ERP that caps its page size must not turn into a report built from
# page 1 alone. 100 pages is far beyond a daily export and stops a
# misbehaving "next" link from looping the morning job forever.
MAX_PAGES = 100


def _page_url(url: str, page: int) -> str:
    """Return ``url`` with its ``page`` query parameter set to ``page``."""
    parts = urllib.parse.urlparse(url)
    query = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if key != "page"
    ]
    query.append(("page", str(page)))
    return urllib.parse.urlunparse(parts._replace(query=urllib.parse.urlencode(query)))


def _next_page_url(current_url: str, payload) -> str | None:
    """Work out the next page's URL from one page's payload, or None.

    Two conventions are supported, because ERPs use both: an explicit
    ``next`` link on a ``{"trips": [...]}`` envelope (absolute or
    relative to the current URL, ``null`` on the last page), and a
    ``page`` / ``total_pages`` pair, where the next page is the same
    URL with its ``page`` query parameter advanced. A bare list or an
    envelope with neither marker is a single, complete response.
    """
    if not isinstance(payload, dict) or "trips" not in payload:
        return None
    if "next" in payload:
        nxt = payload["next"]
        if nxt is None:
            return None
        if not isinstance(nxt, str) or not nxt.strip():
            raise ApiError(f"GET {current_url} returned an invalid 'next' link: {nxt!r}")
        return urllib.parse.urljoin(current_url, nxt)
    page = payload.get("page")
    total = payload.get("total_pages")
    if page is None and total is None:
        return None
    if (
        not isinstance(page, int)
        or isinstance(page, bool)
        or not isinstance(total, int)
        or isinstance(total, bool)
        or page < 1
        or total < page
    ):
        raise ApiError(
            f"GET {current_url} returned invalid pagination fields: "
            f"page={page!r}, total_pages={total!r}"
        )
    if page >= total:
        return None
    return _page_url(current_url, page + 1)


def fetch_trips(
    url: str,
    token: str | None = None,
    timeout: float = 15.0,
    retries: int = 3,
    backoff_seconds: float = 1.0,
    max_pages: int = MAX_PAGES,
):
    """GET trips from ``url``, following pagination to the last page.

    Returns exactly what :func:`fetch_json` returns for a single-page
    endpoint. When the endpoint paginates (see :func:`_next_page_url`),
    every page is fetched and the records are merged into one
    ``{"trips": [...]}`` payload, so the caller validates the whole
    period — never just the first page, which would read as a quiet
    day. A page that changes shape, a ``next`` link that cycles, or
    more than ``max_pages`` pages is an :class:`ApiError`, for the
    same reason a non-JSON body is: a partial fetch must not look
    like a complete one.
    """
    payload = fetch_json(
        url, token=token, timeout=timeout, retries=retries, backoff_seconds=backoff_seconds
    )
    if not isinstance(payload, dict) or not isinstance(payload.get("trips"), list):
        return payload

    records = list(payload["trips"])
    visited = {url}
    current_url = url
    current = payload
    pages = 1
    while True:
        next_url = _next_page_url(current_url, current)
        if next_url is None:
            break
        if next_url in visited:
            raise ApiError(f"GET {url} pagination cycles back to {next_url}")
        if pages >= max_pages:
            raise ApiError(f"GET {url} pagination exceeded {max_pages} pages")
        visited.add(next_url)
        current = fetch_json(
            next_url,
            token=token,
            timeout=timeout,
            retries=retries,
            backoff_seconds=backoff_seconds,
        )
        if not isinstance(current, dict) or not isinstance(current.get("trips"), list):
            raise ApiError(
                f"GET {next_url} returned a page without a 'trips' list; "
                "refusing to report a partial period"
            )
        records.extend(current["trips"])
        current_url = next_url
        pages += 1
    if pages == 1:
        return payload
    return {"trips": records}
