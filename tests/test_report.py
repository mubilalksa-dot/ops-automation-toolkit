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

    def test_fuel_outlier_flagged_against_fleet_median(self):
        # Median of 20, 20 and 32 L/100 km is 20; 32 is 60% above it.
        summary = build_summary(
            [
                trip("T-1", distance=300, fuel=60, vehicle="TRK-1"),
                trip("T-2", distance=300, fuel=60, vehicle="TRK-2"),
                trip("T-3", distance=300, fuel=96, vehicle="TRK-3"),
            ]
        )
        self.assertEqual(len(summary.fuel_outliers), 1)
        outlier = summary.fuel_outliers[0]
        self.assertEqual(outlier["vehicle"], "TRK-3")
        self.assertAlmostEqual(outlier["fuel_per_100km"], 32.0)
        self.assertAlmostEqual(outlier["fleet_median_per_100km"], 20.0)
        self.assertAlmostEqual(outlier["pct_above_median"], 60.0)
        self.assertIn("Fuel outliers", render_markdown(summary))
        self.assertEqual(alert_payload(summary)["fuel_outliers"], summary.fuel_outliers)

    def test_fuel_outlier_needs_minimum_distance(self):
        # TRK-3 looks thirsty but only covered 40 km, below the 100 km
        # guard, so it is left out of the median and the flags.
        summary = build_summary(
            [
                trip("T-1", distance=300, fuel=60, vehicle="TRK-1"),
                trip("T-2", distance=300, fuel=60, vehicle="TRK-2"),
                trip("T-3", distance=40, fuel=40, vehicle="TRK-3"),
            ]
        )
        self.assertEqual(summary.fuel_outliers, [])

    def test_fuel_outlier_needs_two_eligible_vehicles(self):
        summary = build_summary([trip("T-1", distance=300, fuel=120)])
        self.assertEqual(summary.fuel_outliers, [])

    def test_fuel_rates_aggregate_per_vehicle(self):
        # Two ordinary trips for TRK-3 average out to a normal rate, so
        # neither trip on its own should flag the vehicle.
        summary = build_summary(
            [
                trip("T-1", distance=300, fuel=60, vehicle="TRK-1"),
                trip("T-2", distance=300, fuel=60, vehicle="TRK-2"),
                trip("T-3", distance=150, fuel=60, vehicle="TRK-3"),
                trip("T-4", distance=150, fuel=0, vehicle="TRK-3"),
            ]
        )
        self.assertEqual(summary.fuel_outliers, [])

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
