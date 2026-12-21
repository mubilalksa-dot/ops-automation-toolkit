import tempfile
import unittest
from pathlib import Path

from ops_automation.ingest import load_maintenance, load_trips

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
