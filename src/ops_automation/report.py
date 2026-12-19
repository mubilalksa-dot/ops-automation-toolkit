"""Daily operations summary built from trip and maintenance exports."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field

from .ingest import MaintenanceRecord, Trip

LONG_TRIP_HOURS = 12


@dataclass
class Summary:
    trips_total: int = 0
    trips_completed: int = 0
    trips_cancelled: int = 0
    trips_open: int = 0
    distance_km: float = 0.0
    fuel_litres: float = 0.0
    fuel_per_100km: float | None = None
    busiest_vehicles: list[dict] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    maintenance: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def build_summary(
    trips: list[Trip],
    maintenance: list[MaintenanceRecord] | None = None,
) -> Summary:
    summary = Summary(trips_total=len(trips))
    by_vehicle: Counter[str] = Counter()

    for trip in trips:
        by_vehicle[trip.vehicle] += 1
        if trip.status == "completed":
            summary.trips_completed += 1
            summary.distance_km += trip.distance_km
            summary.fuel_litres += trip.fuel_litres
        elif trip.status == "cancelled":
            summary.trips_cancelled += 1
        else:
            summary.trips_open += 1

        hours = trip.duration_hours
        if trip.status == "completed" and hours is None:
            summary.flags.append(f"{trip.trip_id}: completed but no end time")
        elif hours is not None and hours > LONG_TRIP_HOURS:
            summary.flags.append(
                f"{trip.trip_id}: {hours:.1f}h on the road ({trip.driver}, {trip.vehicle})"
            )
        if trip.status == "completed" and trip.distance_km > 0 and trip.fuel_litres == 0:
            summary.flags.append(f"{trip.trip_id}: distance recorded, no fuel entry")

    if summary.distance_km > 0:
        summary.fuel_per_100km = round(summary.fuel_litres / summary.distance_km * 100, 2)
    summary.distance_km = round(summary.distance_km, 1)
    summary.fuel_litres = round(summary.fuel_litres, 1)
    summary.busiest_vehicles = [
        {"vehicle": vehicle, "trips": count}
        for vehicle, count in by_vehicle.most_common(5)
    ]

    for record in maintenance or []:
        if record.state == "ok":
            continue
        summary.maintenance.append(
            {
                "vehicle": record.vehicle,
                "state": record.state,
                "km_since_service": round(record.km_since_service),
                "km_remaining": round(record.km_remaining),
            }
        )
    summary.maintenance.sort(key=lambda item: item["km_remaining"])
    return summary


def render_markdown(summary: Summary, errors: list[str] | None = None) -> str:
    lines = [
        "# Daily operations summary",
        "",
        f"- Trips: {summary.trips_total} "
        f"({summary.trips_completed} completed, {summary.trips_open} open, "
        f"{summary.trips_cancelled} cancelled)",
        f"- Distance (completed): {summary.distance_km:,.1f} km",
        f"- Fuel (completed): {summary.fuel_litres:,.1f} L",
    ]
    if summary.fuel_per_100km is not None:
        lines.append(f"- Fuel use: {summary.fuel_per_100km} L/100 km")

    if summary.busiest_vehicles:
        lines += ["", "## Busiest vehicles", ""]
        lines += [
            f"- {item['vehicle']}: {item['trips']} trip"
            f"{'s' if item['trips'] != 1 else ''}"
            for item in summary.busiest_vehicles
        ]

    if summary.maintenance:
        lines += ["", "## Maintenance watch", ""]
        for item in summary.maintenance:
            lines.append(
                f"- {item['vehicle']}: {item['state']}, "
                f"{item['km_since_service']:,} km since service "
                f"({item['km_remaining']:,} km remaining)"
            )

    if summary.flags:
        lines += ["", "## Needs a look", ""]
        lines += [f"- {flag}" for flag in summary.flags]

    if errors:
        lines += ["", "## Rows skipped while loading", ""]
        lines += [f"- {error}" for error in errors]

    return "\n".join(lines) + "\n"
