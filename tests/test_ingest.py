import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ops_automation.ingest import (
    filter_trips,
    load_maintenance,
    load_trips,
    resolve_timezone,
)

HEADER = "trip_id,driver,vehicle,started_at,ended_at,distance_km,fuel_litres,status\n"


def write_csv(text: str) -> Path:
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".csv", delete=False, encoding="utf-8"
    )
    handle.write(text)
    handle.close()
    return Path(handle.name)


class LoadTripsTests(unittest.TestCase):
    def test_loads_clean_rows(self):
        path = write_csv(
            HEADER
            + "T-1,Ahmed,TRK-101,2026-12-01 06:30,2026-12-01 11:00,320,74,completed\n"
        )
        trips, errors = load_trips(path)
        self.assertEqual(errors, [])
        self.assertEqual(len(trips), 1)
        self.assertAlmostEqual(trips[0].duration_hours, 4.5)

    def test_duplicate_and_bad_rows_are_reported_not_fatal(self):
        path = write_csv(
            HEADER
            + "T-1,Ahmed,TRK-101,2026-12-01 06:30,,320,74,completed\n"
            + "T-1,Ahmed,TRK-101,2026-12-01 06:30,,320,74,completed\n"
            + "T-2,Sara,TRK-102,not-a-date,,10,2,completed\n"
            + ",Sara,TRK-102,2026-12-01 07:00,,10,2,completed\n"
        )
        trips, errors = load_trips(path)
        self.assertEqual([t.trip_id for t in trips], ["T-1"])
        self.assertEqual(len(errors), 3)

    def test_missing_columns_raise(self):
        path = write_csv("trip_id,driver\nT-1,Ahmed\n")
        with self.assertRaises(ValueError):
            load_trips(path)

    def test_thousands_separator_numbers(self):
        path = write_csv(
            HEADER
            + 'T-9,Omar,TRK-9,2026-12-01 06:30,2026-12-01 18:30,"1,240",290,completed\n'
        )
        trips, _ = load_trips(path)
        self.assertEqual(trips[0].distance_km, 1240)


MULTI_DAY = (
    HEADER
    + "T-1,Ahmed,TRK-101,2026-11-30 23:30,2026-12-01 01:00,100,24,completed\n"
    + "T-2,Sara,TRK-102,2026-12-01 00:00,2026-12-01 02:00,100,24,completed\n"
    + "T-3,Omar,TRK-103,2026-12-01 23:59,2026-12-02 01:00,100,24,completed\n"
    + "T-4,Yusuf,TRK-101,2026-12-02 06:00,2026-12-02 09:00,100,24,completed\n"
)


class FilterTripsTests(unittest.TestCase):
    def _trips(self):
        trips, errors = load_trips(write_csv(MULTI_DAY))
        self.assertEqual(errors, [])
        return trips

    def test_no_filter_returns_everything(self):
        self.assertEqual(len(filter_trips(self._trips())), 4)

    def test_on_date_keeps_only_that_calendar_day(self):
        kept = filter_trips(self._trips(), on_date=date(2026, 12, 1))
        # T-2 starts at 00:00 and T-3 at 23:59 on the day: both count.
        # T-1 only ended on the day (started 30 Nov) and T-4 is the next day.
        self.assertEqual([t.trip_id for t in kept], ["T-2", "T-3"])

    def test_since_is_inclusive_of_the_boundary_day(self):
        kept = filter_trips(self._trips(), since=date(2026, 12, 1))
        self.assertEqual([t.trip_id for t in kept], ["T-2", "T-3", "T-4"])
        kept = filter_trips(self._trips(), since=date(2026, 12, 2))
        self.assertEqual([t.trip_id for t in kept], ["T-4"])

    def test_date_with_no_trips_gives_empty_list(self):
        self.assertEqual(
            filter_trips(self._trips(), on_date=date(2026, 12, 25)), []
        )

    def test_on_date_and_since_together_are_rejected(self):
        with self.assertRaises(ValueError):
            filter_trips(
                self._trips(),
                on_date=date(2026, 12, 1),
                since=date(2026, 12, 1),
            )


class TimezoneTests(unittest.TestCase):
    def test_no_tz_keeps_timestamps_as_is(self):
        path = write_csv(
            HEADER
            + "T-1,Ahmed,TRK-101,2026-12-01 06:30,2026-12-01 11:00,320,74,completed\n"
            + "T-2,Sara,TRK-102,2026-12-01T06:30:00+00:00,2026-12-01T11:00:00+00:00,320,74,completed\n"
        )
        trips, errors = load_trips(path)
        self.assertEqual(errors, [])
        self.assertIsNone(trips[0].started_at.tzinfo)
        self.assertEqual(trips[0].started_at.hour, 6)
        self.assertEqual(trips[1].started_at.utcoffset(), timedelta(0))

    def test_naive_timestamps_are_read_as_wall_clock_in_tz(self):
        path = write_csv(
            HEADER
            + "T-1,Ahmed,TRK-101,2026-12-01 06:30,2026-12-01 11:00,320,74,completed\n"
        )
        trips, _ = load_trips(path, tz=ZoneInfo("Asia/Riyadh"))
        start = trips[0].started_at
        self.assertEqual((start.hour, start.minute), (6, 30))
        self.assertEqual(start.utcoffset(), timedelta(hours=3))
        self.assertAlmostEqual(trips[0].duration_hours, 4.5)

    def test_aware_timestamps_are_converted_to_tz(self):
        path = write_csv(
            HEADER
            + "T-1,Ahmed,TRK-101,2026-12-01T01:30:00+00:00,2026-12-01T06:00:00+00:00,320,74,completed\n"
        )
        trips, _ = load_trips(path, tz=ZoneInfo("Asia/Riyadh"))
        start = trips[0].started_at
        # 01:30 UTC is 04:30 in Riyadh (UTC+3), the same calendar day...
        self.assertEqual((start.date(), start.hour, start.minute), (date(2026, 12, 1), 4, 30))
        self.assertAlmostEqual(trips[0].duration_hours, 4.5)
        # ...but 20:30 the previous evening in New York (UTC-5).
        trips, _ = load_trips(path, tz=ZoneInfo("America/New_York"))
        start = trips[0].started_at
        self.assertEqual((start.date(), start.hour, start.minute), (date(2026, 11, 30), 20, 30))

    def test_tz_changes_which_calendar_day_a_trip_belongs_to(self):
        # 22:30 UTC on 30 Nov is 01:30 on 1 Dec in Riyadh.
        path = write_csv(
            HEADER
            + "T-1,Ahmed,TRK-101,2026-11-30T22:30:00Z,2026-12-01T02:00:00Z,100,24,completed\n"
        )
        trips, _ = load_trips(path)
        self.assertEqual(filter_trips(trips, on_date=date(2026, 12, 1)), [])
        trips, _ = load_trips(path, tz=ZoneInfo("Asia/Riyadh"))
        kept = filter_trips(trips, on_date=date(2026, 12, 1))
        self.assertEqual([t.trip_id for t in kept], ["T-1"])

    def test_resolve_timezone_rejects_unknown_names(self):
        self.assertEqual(resolve_timezone("UTC").key, "UTC")
        with self.assertRaises(ValueError):
            resolve_timezone("Not/AZone")


class MaintenanceTests(unittest.TestCase):
    def test_states(self):
        path = write_csv(
            "vehicle,current_km,last_service_km,interval_km\n"
            "TRK-1,105000,100000,10000\n"
            "TRK-2,109700,100000,10000\n"
            "TRK-3,112000,100000,10000\n"
        )
        records, errors = load_maintenance(path)
        self.assertEqual(errors, [])
        self.assertEqual([r.state for r in records], ["ok", "due-soon", "overdue"])

    def test_due_soon_window_is_configurable(self):
        path = write_csv(
            "vehicle,current_km,last_service_km,interval_km\n"
            "TRK-1,109200,100000,10000\n"
        )
        records, _ = load_maintenance(path)
        self.assertEqual([r.state for r in records], ["ok"])
        records, _ = load_maintenance(path, due_soon_km=1000)
        self.assertEqual([r.state for r in records], ["due-soon"])
        with self.assertRaises(ValueError):
            load_maintenance(path, due_soon_km=-1)


if __name__ == "__main__":
    unittest.main()
