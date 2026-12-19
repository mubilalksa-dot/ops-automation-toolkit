import unittest
from datetime import datetime, timedelta

from ops_automation.alerts import alert_payload
from ops_automation.ingest import MaintenanceRecord, Trip
from ops_automation.report import build_summary, render_markdown


def trip(trip_id, status="completed", hours=5, distance=300, fuel=70, vehicle="TRK-101"):
    start = datetime(2026, 12, 1, 6, 30)
    return Trip(
        trip_id=trip_id,
        driver="Ahmed",
        vehicle=vehicle,
        started_at=start,
        ended_at=start + timedelta(hours=hours) if hours is not None else None,
        distance_km=distance,
        fuel_litres=fuel,
        status=status,
    )


class SummaryTests(unittest.TestCase):
    def test_totals_only_count_completed(self):
        summary = build_summary(
            [trip("T-1"), trip("T-2", status="cancelled"), trip("T-3", status="open")]
        )
        self.assertEqual(summary.trips_total, 3)
        self.assertEqual(summary.trips_completed, 1)
        self.assertEqual(summary.distance_km, 300)
        self.assertAlmostEqual(summary.fuel_per_100km, 23.33)

    def test_flags_long_and_incomplete_trips(self):
        summary = build_summary([trip("T-1", hours=14), trip("T-2", hours=None)])
        self.assertEqual(len(summary.flags), 2)

    def test_maintenance_watch_sorted_by_urgency(self):
        summary = build_summary(
            [],
            [
                MaintenanceRecord("TRK-2", 109700, 100000, 10000),
                MaintenanceRecord("TRK-3", 112000, 100000, 10000),
                MaintenanceRecord("TRK-1", 101000, 100000, 10000),
            ],
        )
        self.assertEqual(
            [m["vehicle"] for m in summary.maintenance], ["TRK-3", "TRK-2"]
        )

    def test_markdown_and_alert_payload(self):
        summary = build_summary([trip("T-1")])
        text = render_markdown(summary, errors=["line 4: duplicate"])
        self.assertIn("Daily operations summary", text)
        self.assertIn("Rows skipped", text)
        payload = alert_payload(summary)
        self.assertEqual(payload["severity"], "low")
        self.assertIn("1/1 trips completed", payload["headline"])


if __name__ == "__main__":
    unittest.main()
