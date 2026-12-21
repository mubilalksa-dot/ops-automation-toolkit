import unittest

from ops_automation.cli import build_parser


class ThresholdOptionTests(unittest.TestCase):
    def test_report_threshold_defaults_match_previous_behaviour(self):
        args = build_parser().parse_args(["report", "trips.csv"])
        self.assertEqual(args.long_trip_hours, 12)
        self.assertEqual(args.maintenance_due_soon_km, 500)

    def test_notify_threshold_defaults_match_previous_behaviour(self):
        args = build_parser().parse_args(
            ["notify", "trips.csv", "--webhook", "https://example.invalid"]
        )
        self.assertEqual(args.long_trip_hours, 12)
        self.assertEqual(args.maintenance_due_soon_km, 500)

    def test_thresholds_can_be_set(self):
        args = build_parser().parse_args(
            [
                "report",
                "trips.csv",
                "--long-trip-hours",
                "8.5",
                "--maintenance-due-soon-km",
                "1000",
            ]
        )
        self.assertEqual(args.long_trip_hours, 8.5)
        self.assertEqual(args.maintenance_due_soon_km, 1000)

    def test_invalid_thresholds_are_rejected(self):
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["report", "trips.csv", "--long-trip-hours", "0"])
        with self.assertRaises(SystemExit):
            parser.parse_args(
                ["report", "trips.csv", "--maintenance-due-soon-km", "-1"]
            )


if __name__ == "__main__":
    unittest.main()
