import unittest
from datetime import datetime, timedelta

from ops_automation.alerts import alert_payload
from ops_automation.ingest import MaintenanceRecord, Trip
from ops_automation.report import (
    build_fuel_history,
    build_summary,
    build_trend,
    render_html,
    render_markdown,
)


def trip(trip_id, status="completed", hours=5, distance=300, fuel=70, vehicle="TRK-101", driver="Ahmed"):
    start = datetime(2026, 12, 1, 6, 30)
    return Trip(
        trip_id=trip_id,
        driver=driver,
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

    def test_long_trip_threshold_is_configurable(self):
        # An 8-hour trip is fine under the 12-hour default...
        self.assertEqual(build_summary([trip("T-1", hours=8)]).flags, [])
        # ...but flagged when the threshold is lowered to 6 hours.
        summary = build_summary([trip("T-1", hours=8)], long_trip_hours=6)
        self.assertEqual(len(summary.flags), 1)
        self.assertIn("8.0h on the road", summary.flags[0])
        # A trip exactly at the threshold is not over it.
        self.assertEqual(
            build_summary([trip("T-1", hours=6)], long_trip_hours=6).flags, []
        )

    def test_long_trip_threshold_must_be_positive(self):
        with self.assertRaises(ValueError):
            build_summary([trip("T-1")], long_trip_hours=0)

    def test_maintenance_due_soon_window_is_configurable(self):
        # 800 km remaining: ok under the 500 km default window...
        record = MaintenanceRecord("TRK-1", 109200, 100000, 10000)
        self.assertEqual(build_summary([], [record]).maintenance, [])
        # ...due soon under a 1,000 km window.
        wide = MaintenanceRecord("TRK-1", 109200, 100000, 10000, due_soon_km=1000)
        summary = build_summary([], [wide])
        self.assertEqual([m["state"] for m in summary.maintenance], ["due-soon"])
        # And 300 km remaining stays ok under a narrow 200 km window.
        narrow = MaintenanceRecord("TRK-1", 109700, 100000, 10000, due_soon_km=200)
        self.assertEqual(build_summary([], [narrow]).maintenance, [])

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

    def test_maintenance_forecast_uses_recent_daily_pace(self):
        # TRK-101 ran 300 km on one day in the export, so its pace is
        # 300 km/day; with 300 km remaining it is ~1 day from due.
        record = MaintenanceRecord("TRK-101", 109700, 100000, 10000)
        summary = build_summary([trip("T-1", distance=300)], [record])
        entry = summary.maintenance[0]
        self.assertEqual(entry["avg_daily_km"], 300.0)
        self.assertEqual(entry["estimated_days_until_due"], 1.0)
        self.assertIn("~1 day until due at recent pace 300.0 km/day",
                      render_markdown(summary))

    def test_maintenance_forecast_averages_over_active_days(self):
        # 600 km spread over two distinct days is a 300 km/day pace,
        # not 600 km/day from adding the trips together.
        def dated(trip_id, day, distance):
            start = datetime(2026, 12, day, 6, 30)
            return Trip(trip_id, "Ahmed", "TRK-101", start,
                        start + timedelta(hours=5), distance, 60, "completed")

        record = MaintenanceRecord("TRK-101", 109000, 100000, 10000, due_soon_km=1500)
        summary = build_summary(
            [dated("T-1", 1, 400), dated("T-2", 2, 200)], [record]
        )
        entry = summary.maintenance[0]
        self.assertEqual(entry["avg_daily_km"], 300.0)
        self.assertEqual(entry["estimated_days_until_due"], 3.3)

    def test_maintenance_forecast_overdue_is_due_now(self):
        record = MaintenanceRecord("TRK-101", 112000, 100000, 10000)
        summary = build_summary([trip("T-1", distance=300)], [record])
        entry = summary.maintenance[0]
        self.assertEqual(entry["state"], "overdue")
        self.assertEqual(entry["estimated_days_until_due"], 0.0)
        self.assertIn("due now at recent pace", render_markdown(summary))

    def test_maintenance_forecast_is_none_without_a_pace(self):
        # No trips at all for this vehicle: no pace, no invented days.
        record = MaintenanceRecord("TRK-999", 109700, 100000, 10000)
        summary = build_summary([trip("T-1", distance=300)], [record])
        entry = summary.maintenance[0]
        self.assertIsNone(entry["avg_daily_km"])
        self.assertIsNone(entry["estimated_days_until_due"])
        self.assertNotIn("recent pace", render_markdown(summary))
        # The forecast travels in JSON and the webhook payload too.
        self.assertEqual(
            summary.to_dict()["maintenance"][0]["estimated_days_until_due"], None
        )
        self.assertEqual(alert_payload(summary)["maintenance"], summary.maintenance)

    def test_maintenance_forecast_ignores_open_and_cancelled_distance(self):
        # Only completed trips set the pace, like the headline numbers.
        record = MaintenanceRecord("TRK-101", 109700, 100000, 10000)
        summary = build_summary(
            [trip("T-1", status="open", distance=900)], [record]
        )
        self.assertIsNone(summary.maintenance[0]["avg_daily_km"])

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

    def test_trend_deltas_and_percentages(self):
        previous = build_summary(
            [trip("P-1"), trip("P-2", status="cancelled")]
        )
        current = build_summary([trip("T-1"), trip("T-2"), trip("T-3")])
        current.trend = build_trend(current, previous)
        trend = current.trend
        self.assertEqual(trend["trips_total"], {"current": 3, "previous": 2, "delta": 1, "pct_change": 50.0})
        self.assertEqual(trend["trips_completed"]["delta"], 2)
        self.assertEqual(trend["distance_km"]["current"], 900.0)
        self.assertEqual(trend["distance_km"]["previous"], 300.0)
        self.assertEqual(trend["distance_km"]["pct_change"], 200.0)
        self.assertIn("Compared with previous period", render_markdown(current))
        self.assertEqual(alert_payload(current)["trend"], trend)

    def test_trend_pct_change_is_none_when_previous_is_zero(self):
        previous = build_summary([])
        current = build_summary([trip("T-1")])
        trend = build_trend(current, previous)
        self.assertEqual(trend["distance_km"]["delta"], 300.0)
        self.assertIsNone(trend["distance_km"]["pct_change"])
        self.assertIsNone(trend["fuel_per_100km"]["previous"])

    def test_fuel_history_flags_vehicle_worse_than_itself(self):
        # TRK-1 went from 20 to 32 L/100 km (+60%) against its own
        # previous period, even though the fleet median moved with it
        # and the median check alone flags nobody here.
        previous = [
            trip("P-1", distance=300, fuel=60, vehicle="TRK-1"),
            trip("P-2", distance=300, fuel=60, vehicle="TRK-2"),
        ]
        current = [
            trip("T-1", distance=300, fuel=96, vehicle="TRK-1"),
            # TRK-2 is unchanged against itself, so it is not flagged.
            trip("T-2", distance=300, fuel=60, vehicle="TRK-2"),
        ]
        history = build_fuel_history(current, previous)
        self.assertEqual(len(history), 1)
        entry = history[0]
        self.assertEqual(entry["vehicle"], "TRK-1")
        self.assertAlmostEqual(entry["fuel_per_100km"], 32.0)
        self.assertAlmostEqual(entry["previous_fuel_per_100km"], 20.0)
        self.assertAlmostEqual(entry["pct_above_own_previous"], 60.0)

    def test_fuel_history_boundary_is_not_flagged(self):
        # Exactly 25% above its own previous rate is not *more than*
        # 25% above it, matching the fleet-median check's boundary.
        previous = [trip("P-1", distance=300, fuel=60, vehicle="TRK-1")]
        current = [trip("T-1", distance=300, fuel=75, vehicle="TRK-1")]
        self.assertEqual(build_fuel_history(current, previous), [])

    def test_fuel_history_needs_minimum_distance_in_both_periods(self):
        previous = [trip("P-1", distance=300, fuel=60, vehicle="TRK-1")]
        short_current = [trip("T-1", distance=40, fuel=40, vehicle="TRK-1")]
        self.assertEqual(build_fuel_history(short_current, previous), [])
        short_previous = [trip("P-1", distance=40, fuel=8, vehicle="TRK-1")]
        current = [trip("T-1", distance=300, fuel=120, vehicle="TRK-1")]
        self.assertEqual(build_fuel_history(current, short_previous), [])

    def test_fuel_history_skips_new_and_zero_previous_vehicles(self):
        previous = [
            trip("P-1", distance=300, fuel=60, vehicle="TRK-1"),
            trip("P-2", distance=300, fuel=0, vehicle="TRK-2"),
        ]
        current = [
            # New vehicle: no own history to compare against.
            trip("T-1", distance=300, fuel=120, vehicle="TRK-9"),
            # Previous rate was 0 (no fuel recorded): no honest baseline.
            trip("T-2", distance=300, fuel=120, vehicle="TRK-2"),
            trip("T-3", distance=300, fuel=60, vehicle="TRK-1"),
        ]
        self.assertEqual(build_fuel_history(current, previous), [])

    def test_fuel_history_ignores_open_and_cancelled_trips(self):
        previous = [trip("P-1", distance=300, fuel=60, vehicle="TRK-1")]
        current = [
            trip("T-1", status="open", distance=300, fuel=120, vehicle="TRK-1"),
            trip("T-2", status="cancelled", distance=300, fuel=120, vehicle="TRK-1"),
        ]
        self.assertEqual(build_fuel_history(current, previous), [])

    def test_fuel_history_in_markdown_html_json_and_payload(self):
        previous = [trip("P-1", distance=300, fuel=60, vehicle="TRK-1")]
        current_trips = [trip("T-1", distance=300, fuel=96, vehicle="TRK-1")]
        summary = build_summary(current_trips)
        summary.fuel_history = build_fuel_history(current_trips, previous)
        self.assertIn("Fuel vs own history", render_markdown(summary))
        self.assertIn("Fuel vs own history", render_html(summary))
        self.assertEqual(summary.to_dict()["fuel_history"], summary.fuel_history)
        payload = alert_payload(summary)
        self.assertEqual(payload["fuel_history"], summary.fuel_history)
        self.assertEqual(payload["severity"], "normal")

    def test_no_trend_section_without_compare(self):
        summary = build_summary([trip("T-1")])
        self.assertIsNone(summary.trend)
        self.assertNotIn("Compared with previous period", render_markdown(summary))
        self.assertNotIn("trend", alert_payload(summary))

    def test_driver_summary_aggregates_completed_distance_and_fuel(self):
        summary = build_summary(
            [
                trip("T-1", driver="Ahmed", distance=300, fuel=60),
                trip("T-2", driver="Ahmed", distance=100, fuel=20),
                trip("T-3", driver="Sara", distance=200, fuel=50),
                # Open/cancelled trips count for the driver but add no
                # distance or fuel, matching the headline numbers.
                trip("T-4", driver="Sara", status="open", distance=0, fuel=0),
                trip("T-5", driver="Sara", status="cancelled", distance=0, fuel=0),
            ]
        )
        self.assertEqual([d["driver"] for d in summary.drivers], ["Ahmed", "Sara"])
        ahmed, sara = summary.drivers
        self.assertEqual(
            (ahmed["trips"], ahmed["trips_completed"], ahmed["distance_km"], ahmed["fuel_litres"]),
            (2, 2, 400.0, 80.0),
        )
        self.assertAlmostEqual(ahmed["fuel_per_100km"], 20.0)
        self.assertEqual(
            (sara["trips"], sara["trips_completed"], sara["trips_open"], sara["trips_cancelled"]),
            (3, 1, 1, 1),
        )
        self.assertAlmostEqual(sara["fuel_per_100km"], 25.0)

    def test_driver_summary_sorts_by_distance_then_name(self):
        summary = build_summary(
            [
                trip("T-1", driver="Zara", distance=100, fuel=20),
                trip("T-2", driver="Bilal", distance=100, fuel=20),
                trip("T-3", driver="Omar", distance=500, fuel=100),
            ]
        )
        self.assertEqual(
            [d["driver"] for d in summary.drivers], ["Omar", "Bilal", "Zara"]
        )

    def test_driver_summary_blank_driver_is_labelled(self):
        summary = build_summary([trip("T-1", driver="  ")])
        self.assertEqual(summary.drivers[0]["driver"], "(no driver recorded)")
        self.assertIn("(no driver recorded)", render_markdown(summary))

    def test_driver_summary_no_completed_distance_has_no_fuel_rate(self):
        summary = build_summary([trip("T-1", status="open", distance=0, fuel=0)])
        self.assertIsNone(summary.drivers[0]["fuel_per_100km"])
        self.assertNotIn("L/100 km", render_markdown(summary).split("## By driver")[1])

    def test_driver_summary_in_markdown_json_and_payload(self):
        summary = build_summary([trip("T-1", driver="Ahmed")])
        self.assertIn("## By driver", render_markdown(summary))
        self.assertEqual(summary.to_dict()["drivers"], summary.drivers)
        self.assertEqual(alert_payload(summary)["drivers"], summary.drivers)

    def test_driver_summary_empty_without_trips(self):
        summary = build_summary([])
        self.assertEqual(summary.drivers, [])
        self.assertNotIn("By driver", render_markdown(summary))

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


class HtmlReportTests(unittest.TestCase):
    def test_html_is_standalone_document_with_all_sections(self):
        record = MaintenanceRecord("TRK-101", 109700, 100000, 10000)
        summary = build_summary([trip("T-1", hours=14)], [record])
        text = render_html(summary, errors=["line 4: duplicate"])
        self.assertTrue(text.startswith("<!DOCTYPE html>"))
        self.assertIn("</html>", text)
        self.assertIn("Daily operations summary", text)
        self.assertIn("By driver", text)
        self.assertIn("Maintenance watch", text)
        self.assertIn("Needs a look", text)
        self.assertIn("Rows skipped while loading", text)
        self.assertIn("line 4: duplicate", text)
        # Self-contained: no scripts or external assets to fetch.
        self.assertNotIn("<script", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)

    def test_html_escapes_free_text_from_the_export(self):
        summary = build_summary(
            [trip("T-1", driver="<script>alert(1)</script>", vehicle="A & B")]
        )
        text = render_html(summary)
        self.assertNotIn("<script>alert(1)</script>", text)
        self.assertIn("&lt;script&gt;", text)

    def test_html_omits_empty_sections(self):
        text = render_html(build_summary([]))
        self.assertNotIn("By driver", text)
        self.assertNotIn("Maintenance watch", text)
        self.assertNotIn("Needs a look", text)

    def test_html_includes_trend_when_compared(self):
        previous = build_summary([trip("P-1")])
        current = build_summary([trip("T-1"), trip("T-2")])
        current.trend = build_trend(current, previous)
        self.assertIn("Compared with previous period", render_html(current))
