import io
import json
import unittest
import urllib.error
from unittest import mock

from ops_automation.api_client import ApiError, fetch_json, fetch_trips, post_json


class ApiClientTests(unittest.TestCase):
    def test_dry_run_sends_nothing(self):
        result = post_json(
            "https://example.invalid/hook", {"hello": "world"}, dry_run=True
        )
        self.assertEqual(result.status, 0)
        self.assertEqual(json.loads(result.body), {"hello": "world"})


class _FakeResponse:
    def __init__(self, body: str, status: int = 200):
        self._body = body.encode("utf-8")
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetchJsonTests(unittest.TestCase):
    def test_fetch_parses_json_and_sends_bearer_token(self):
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            return_value=_FakeResponse('[{"trip_id": "T-1"}]'),
        ) as urlopen:
            data = fetch_json("https://erp.example.invalid/trips", token="s3cret")
        self.assertEqual(data, [{"trip_id": "T-1"}])
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.headers.get("Authorization"), "Bearer s3cret")

    def test_fetch_without_token_sends_no_authorization(self):
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            return_value=_FakeResponse("[]"),
        ) as urlopen:
            self.assertEqual(fetch_json("https://erp.example.invalid/trips"), [])
        request = urlopen.call_args.args[0]
        self.assertNotIn("Authorization", request.headers)

    def test_fetch_4xx_fails_fast_without_retry(self):
        error = urllib.error.HTTPError(
            "https://erp.example.invalid/trips", 401, "unauthorized", {}, io.BytesIO(b"bad token")
        )
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen", side_effect=error
        ) as urlopen:
            with self.assertRaises(ApiError):
                fetch_json("https://erp.example.invalid/trips", backoff_seconds=0)
        self.assertEqual(urlopen.call_count, 1)

    def test_fetch_retries_5xx_then_succeeds(self):
        error = urllib.error.HTTPError(
            "https://erp.example.invalid/trips", 503, "unavailable", {}, io.BytesIO(b"blip")
        )
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=[error, _FakeResponse('{"trips": []}')],
        ):
            data = fetch_json("https://erp.example.invalid/trips", backoff_seconds=0)
        self.assertEqual(data, {"trips": []})

    def test_fetch_invalid_json_is_an_error_not_an_empty_result(self):
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            return_value=_FakeResponse("<html>login page</html>"),
        ):
            with self.assertRaises(ApiError):
                fetch_json("https://erp.example.invalid/trips")


def _paged_urlopen(pages):
    """Build a urlopen stand-in serving ``pages`` keyed by full URL."""

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        if url not in pages:
            raise AssertionError(f"unexpected fetch: {url}")
        return _FakeResponse(json.dumps(pages[url]))

    return fake_urlopen


class FetchTripsPaginationTests(unittest.TestCase):
    BASE = "https://erp.example.invalid/trips"

    def test_single_page_envelope_is_returned_unchanged(self):
        payload = {"trips": [{"trip_id": "T-1"}], "total": 1}
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen({self.BASE: payload}),
        ) as urlopen:
            self.assertEqual(fetch_trips(self.BASE, backoff_seconds=0), payload)
        self.assertEqual(urlopen.call_count, 1)

    def test_bare_list_is_returned_unchanged(self):
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen({self.BASE: [{"trip_id": "T-1"}]}),
        ):
            self.assertEqual(
                fetch_trips(self.BASE, backoff_seconds=0), [{"trip_id": "T-1"}]
            )

    def test_follows_next_links_and_merges_records_in_order(self):
        pages = {
            self.BASE: {
                "trips": [{"trip_id": "T-1"}],
                "next": "https://erp.example.invalid/trips?page=2",
            },
            "https://erp.example.invalid/trips?page=2": {
                "trips": [{"trip_id": "T-2"}],
                "next": None,
            },
        }
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen(pages),
        ):
            data = fetch_trips(self.BASE, backoff_seconds=0)
        self.assertEqual(
            data, {"trips": [{"trip_id": "T-1"}, {"trip_id": "T-2"}]}
        )

    def test_relative_next_link_is_resolved_against_current_url(self):
        pages = {
            self.BASE: {"trips": [{"trip_id": "T-1"}], "next": "/trips?page=2"},
            "https://erp.example.invalid/trips?page=2": {
                "trips": [{"trip_id": "T-2"}],
                "next": None,
            },
        }
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen(pages),
        ):
            data = fetch_trips(self.BASE, backoff_seconds=0)
        self.assertEqual(len(data["trips"]), 2)

    def test_page_and_total_pages_advances_the_page_parameter(self):
        pages = {
            f"{self.BASE}?status=completed": {
                "trips": [{"trip_id": "T-1"}],
                "page": 1,
                "total_pages": 2,
            },
            f"{self.BASE}?status=completed&page=2": {
                "trips": [{"trip_id": "T-2"}],
                "page": 2,
                "total_pages": 2,
            },
        }
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen(pages),
        ):
            data = fetch_trips(
                f"{self.BASE}?status=completed", backoff_seconds=0
            )
        self.assertEqual(
            [record["trip_id"] for record in data["trips"]], ["T-1", "T-2"]
        )

    def test_cycling_next_link_is_an_error_not_an_endless_loop(self):
        pages = {self.BASE: {"trips": [], "next": self.BASE}}
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen(pages),
        ):
            with self.assertRaises(ApiError):
                fetch_trips(self.BASE, backoff_seconds=0)

    def test_page_limit_is_an_error_not_a_partial_result(self):
        pages = {
            self.BASE: {"trips": [{"trip_id": "T-1"}], "next": f"{self.BASE}?p=2"},
            f"{self.BASE}?p=2": {"trips": [{"trip_id": "T-2"}], "next": f"{self.BASE}?p=3"},
            f"{self.BASE}?p=3": {"trips": [{"trip_id": "T-3"}], "next": None},
        }
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen(pages),
        ):
            with self.assertRaises(ApiError):
                fetch_trips(self.BASE, backoff_seconds=0, max_pages=2)

    def test_later_page_without_trips_list_is_an_error(self):
        pages = {
            self.BASE: {"trips": [{"trip_id": "T-1"}], "next": f"{self.BASE}?p=2"},
            f"{self.BASE}?p=2": {"detail": "session expired"},
        }
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen(pages),
        ):
            with self.assertRaises(ApiError):
                fetch_trips(self.BASE, backoff_seconds=0)

    def test_invalid_pagination_fields_are_an_error(self):
        pages = {self.BASE: {"trips": [], "page": "one", "total_pages": 2}}
        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=_paged_urlopen(pages),
        ):
            with self.assertRaises(ApiError):
                fetch_trips(self.BASE, backoff_seconds=0)


if __name__ == "__main__":
    unittest.main()
