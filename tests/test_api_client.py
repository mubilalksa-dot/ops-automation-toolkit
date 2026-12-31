import io
import json
import unittest
import urllib.error
from unittest import mock

from ops_automation.api_client import ApiError, fetch_json, post_json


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


if __name__ == "__main__":
    unittest.main()
