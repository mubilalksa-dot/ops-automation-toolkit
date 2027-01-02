import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

from ops_automation.api_client import ApiError
from ops_automation.cli import build_parser, main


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


class DateOptionTests(unittest.TestCase):
    def test_date_defaults_are_unfiltered(self):
        for argv in (
            ["report", "trips.csv"],
            ["notify", "trips.csv", "--webhook", "https://example.invalid"],
        ):
            args = build_parser().parse_args(argv)
            self.assertIsNone(args.date)
            self.assertIsNone(args.since)

    def test_date_and_since_parse_to_dates(self):
        args = build_parser().parse_args(
            ["report", "trips.csv", "--date", "2026-12-01"]
        )
        self.assertEqual(args.date, date(2026, 12, 1))
        args = build_parser().parse_args(
            ["report", "trips.csv", "--since", "2026-11-30"]
        )
        self.assertEqual(args.since, date(2026, 11, 30))

    def test_invalid_dates_are_rejected(self):
        parser = build_parser()
        for bad in ("2026-13-01", "01/12/2026", "yesterday"):
            with self.assertRaises(SystemExit):
                parser.parse_args(["report", "trips.csv", "--date", bad])

    def test_date_and_since_cannot_be_combined(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(
                [
                    "report",
                    "trips.csv",
                    "--date",
                    "2026-12-01",
                    "--since",
                    "2026-11-30",
                ]
            )

    def test_report_date_filter_end_to_end(self):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8"
        )
        handle.write(
            "trip_id,driver,vehicle,started_at,ended_at,distance_km,"
            "fuel_litres,status\n"
            "T-1,Ahmed,TRK-101,2026-11-30 06:30,2026-11-30 11:00,320,74,completed\n"
            "T-2,Sara,TRK-102,2026-12-01 06:30,2026-12-01 11:00,320,74,completed\n"
            "T-3,Omar,TRK-103,2026-12-02 06:30,2026-12-02 11:00,320,74,completed\n"
        )
        handle.close()
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["report", str(Path(handle.name)), "--date", "2026-12-01"])
        self.assertEqual(code, 0)
        self.assertIn("Trips: 1 (1 completed", out.getvalue())


class TzOptionTests(unittest.TestCase):
    def test_tz_defaults_to_none_on_report_and_notify(self):
        for argv in (
            ["report", "trips.csv"],
            ["notify", "trips.csv", "--webhook", "https://example.invalid"],
        ):
            self.assertIsNone(build_parser().parse_args(argv).tz)

    def test_tz_parses_to_zoneinfo(self):
        args = build_parser().parse_args(
            ["report", "trips.csv", "--tz", "Asia/Riyadh"]
        )
        self.assertEqual(args.tz.key, "Asia/Riyadh")

    def test_unknown_timezone_is_rejected(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(
                ["report", "trips.csv", "--tz", "Not/AZone"]
            )

    def test_report_tz_and_date_end_to_end(self):
        # 22:30 UTC on 30 Nov is 1 Dec in Riyadh, so --tz Asia/Riyadh
        # together with --date 2026-12-01 keeps the trip; without --tz
        # the same trip belongs to 30 Nov and is filtered out.
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8"
        )
        handle.write(
            "trip_id,driver,vehicle,started_at,ended_at,distance_km,"
            "fuel_litres,status\n"
            "T-1,Ahmed,TRK-101,2026-11-30T22:30:00Z,2026-12-01T02:00:00Z,320,74,completed\n"
        )
        handle.close()
        path = str(Path(handle.name))
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["report", path, "--date", "2026-12-01"])
        self.assertEqual(code, 0)
        self.assertIn("Trips: 0 (0 completed", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(
                ["report", path, "--date", "2026-12-01", "--tz", "Asia/Riyadh"]
            )
        self.assertEqual(code, 0)
        self.assertIn("Trips: 1 (1 completed", out.getvalue())


class CompareOptionTests(unittest.TestCase):
    def _write_csv(self, rows):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8"
        )
        handle.write(
            "trip_id,driver,vehicle,started_at,ended_at,distance_km,"
            "fuel_litres,status\n" + rows
        )
        handle.close()
        return str(Path(handle.name))

    def test_compare_defaults_to_none(self):
        for argv in (
            ["report", "trips.csv"],
            ["notify", "trips.csv", "--webhook", "https://example.invalid"],
        ):
            self.assertIsNone(build_parser().parse_args(argv).compare)

    def test_report_compare_end_to_end(self):
        current = self._write_csv(
            "T-1,Ahmed,TRK-101,2026-12-01 06:30,2026-12-01 11:00,300,60,completed\n"
            "T-2,Sara,TRK-102,2026-12-01 06:30,2026-12-01 11:00,300,60,completed\n"
        )
        previous = self._write_csv(
            "P-1,Ahmed,TRK-101,2026-11-30 06:30,2026-11-30 11:00,300,60,completed\n"
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["report", current, "--compare", previous])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("Compared with previous period", text)
        self.assertIn("Trips: 2 vs 1 (+1, +100.0%)", text)
        self.assertIn("Distance (completed): 600.0 km vs 300.0 km", text)

    def test_report_compare_flags_fuel_vs_own_history_end_to_end(self):
        current = self._write_csv(
            "T-1,Ahmed,TRK-101,2026-12-01 06:30,2026-12-01 11:00,300,96,completed\n"
        )
        previous = self._write_csv(
            "P-1,Ahmed,TRK-101,2026-11-30 06:30,2026-11-30 11:00,300,60,completed\n"
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["report", current, "--compare", previous, "--format", "json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        history = payload["summary"]["fuel_history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["vehicle"], "TRK-101")
        self.assertAlmostEqual(history[0]["pct_above_own_previous"], 60.0)


class StrictExitCodeTests(unittest.TestCase):
    """Exit codes: 0 ok, 1 strict row problems / webhook failure,
    2 the command could not run (bad args, unreadable input)."""

    def _write_csv(self, rows):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8"
        )
        handle.write(
            "trip_id,driver,vehicle,started_at,ended_at,distance_km,"
            "fuel_litres,status\n" + rows
        )
        handle.close()
        return str(Path(handle.name))

    GOOD = "T-1,Ahmed,TRK-101,2026-12-01 06:30,2026-12-01 11:00,320,74,completed\n"
    # A second row reusing T-1 is skipped as a duplicate -> one row error.
    DIRTY = GOOD + "T-1,Sara,TRK-102,2026-12-01 07:00,2026-12-01 12:00,100,20,completed\n"

    def test_strict_defaults_off_on_report_notify_validate(self):
        for argv in (
            ["report", "trips.csv"],
            ["notify", "trips.csv", "--webhook", "https://example.invalid"],
            ["validate", "trips.csv"],
        ):
            self.assertFalse(build_parser().parse_args(argv).strict)

    def test_report_dirty_export_exits_0_without_strict(self):
        path = self._write_csv(self.DIRTY)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["report", path]), 0)

    def test_report_dirty_export_exits_1_with_strict_but_still_reports(self):
        path = self._write_csv(self.DIRTY)
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["report", path, "--strict"])
        self.assertEqual(code, 1)
        self.assertIn("Trips: 1 (1 completed", out.getvalue())

    def test_report_clean_export_exits_0_with_strict(self):
        path = self._write_csv(self.GOOD)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["report", path, "--strict"]), 0)

    def test_notify_dry_run_dirty_export_strict_vs_default(self):
        path = self._write_csv(self.DIRTY)
        argv = ["notify", path, "--webhook", "https://example.invalid", "--dry-run"]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(argv), 0)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(argv + ["--strict"]), 1)

    def test_validate_strict_semantics_unchanged(self):
        path = self._write_csv(self.DIRTY)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["validate", path]), 0)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["validate", path, "--strict"]), 1)

    def test_missing_input_file_exits_2(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["report", "/nonexistent/trips.csv"]), 2)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["validate", "/nonexistent/trips.csv"]), 2)


if __name__ == "__main__":
    unittest.main()


class HtmlFormatTests(unittest.TestCase):
    def test_report_format_defaults_to_markdown(self):
        args = build_parser().parse_args(["report", "trips.csv"])
        self.assertEqual(args.format, "markdown")

    def test_report_html_end_to_end(self):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8"
        )
        handle.write(
            "trip_id,driver,vehicle,started_at,ended_at,distance_km,"
            "fuel_litres,status\n"
            "T-1,Ahmed,TRK-101,2026-12-01 06:30,2026-12-01 11:00,320,74,completed\n"
        )
        handle.close()
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(
                ["report", str(Path(handle.name)), "--format", "html"]
            )
        self.assertEqual(code, 0)
        self.assertTrue(out.getvalue().startswith("<!DOCTYPE html>"))
        self.assertIn("Ahmed", out.getvalue())


class ApiUrlOptionTests(unittest.TestCase):
    RECORDS = [
        {
            "trip_id": "T-1",
            "driver": "Ahmed",
            "vehicle": "TRK-101",
            "started_at": "2026-12-01 06:30",
            "ended_at": "2026-12-01 11:00",
            "distance_km": 320,
            "fuel_litres": 74,
            "status": "completed",
        }
    ]

    def test_api_url_defaults_to_none(self):
        for argv in (
            ["report", "trips.csv"],
            ["notify", "trips.csv", "--webhook", "https://example.invalid"],
        ):
            self.assertIsNone(build_parser().parse_args(argv).api_url)

    def test_report_from_api_end_to_end(self):
        with mock.patch(
            "ops_automation.cli.fetch_trips", return_value=self.RECORDS
        ) as fetch:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["report", "--api-url", "https://erp.example.invalid/trips"])
        self.assertEqual(code, 0)
        self.assertIn("Trips: 1 (1 completed", out.getvalue())
        fetch.assert_called_once()

    def test_notify_from_api_dry_run_end_to_end(self):
        with mock.patch("ops_automation.cli.fetch_trips", return_value=self.RECORDS):
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    [
                        "notify",
                        "--api-url",
                        "https://erp.example.invalid/trips",
                        "--webhook",
                        "https://example.invalid/hook",
                        "--dry-run",
                    ]
                )
        self.assertEqual(code, 0)
        self.assertIn('"headline": "1/1 trips completed', out.getvalue())

    def test_report_from_paginated_api_merges_all_pages(self):
        second = dict(self.RECORDS[0], trip_id="T-2")
        pages = {
            "https://erp.example.invalid/trips": {
                "trips": self.RECORDS,
                "next": "https://erp.example.invalid/trips?page=2",
            },
            "https://erp.example.invalid/trips?page=2": {
                "trips": [second],
                "next": None,
            },
        }

        def fake_urlopen(request, timeout=None):
            import json as _json

            class _Response:
                status = 200

                def read(self):
                    return _json.dumps(pages[request.full_url]).encode("utf-8")

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            return _Response()

        with mock.patch(
            "ops_automation.api_client.urllib.request.urlopen",
            side_effect=fake_urlopen,
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    ["report", "--api-url", "https://erp.example.invalid/trips"]
                )
        self.assertEqual(code, 0)
        self.assertIn("Trips: 2 (2 completed", out.getvalue())

    def test_csv_path_and_api_url_together_exit_2(self):
        with redirect_stdout(io.StringIO()):
            code = main(
                ["report", "trips.csv", "--api-url", "https://erp.example.invalid/trips"]
            )
        self.assertEqual(code, 2)

    def test_no_input_at_all_exits_2(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["report"]), 2)

    def test_unreachable_api_exits_2(self):
        with mock.patch(
            "ops_automation.cli.fetch_trips", side_effect=ApiError("GET failed")
        ):
            with redirect_stdout(io.StringIO()):
                code = main(["report", "--api-url", "https://erp.example.invalid/trips"])
        self.assertEqual(code, 2)
