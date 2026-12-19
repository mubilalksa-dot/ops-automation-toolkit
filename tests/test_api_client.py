import json
import unittest

from ops_automation.api_client import post_json


class ApiClientTests(unittest.TestCase):
    def test_dry_run_sends_nothing(self):
        result = post_json(
            "https://example.invalid/hook", {"hello": "world"}, dry_run=True
        )
        self.assertEqual(result.status, 0)
        self.assertEqual(json.loads(result.body), {"hello": "world"})


if __name__ == "__main__":
    unittest.main()
