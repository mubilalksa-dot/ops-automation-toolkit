"""Daily operations summary built from trip and maintenance exports."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from statistics import median

from .ingest import MaintenanceRecord, Trip

LONG_TRIP_HOURS = 12
# A vehicle is only compared once it has covered at least this much
# completed distance, so one short trip cannot make it look thirsty.
FUEL_MIN_DISTANCE_KM = 100.0
# Flag a vehicle when its fuel use is more than this fraction above the
# fleet median (0.25 = 25% above the median).
FUEL_FLAG_RATIO = 1.25


UNKNOWN_DRIVER = "(no driver recorded)"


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
    drivers: list[dict] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    fuel_outliers: list[dict] = field(default_factory=list)
    fuel_history: list[dict] = field(default_factory=list)
    maintenance: list[dict] = field(default_factory=list)
    trend: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _fuel_outliers(
    per_vehicle: dict[str, tuple[float, float]],
    *,
    min_distance_km: float = FUEL_MIN_DISTANCE_KM,
    flag_ratio: float = FUEL_FLAG_RATIO,
) -> list[dict]:
    """Vehicles using far more fuel than the fleet median.

    ``per_vehicle`` maps a vehicle to ``(distance_km, fuel_litres)`` over
    completed trips. Only vehicles at or above ``min_distance_km`` take
    part — both in the median and in the flags — and at least two such
    vehicles are needed before a median means anything.
    """
    rates: dict[str, float] = {}
    for vehicle, (distance, fuel) in per_vehicle.items():
        if distance >= min_distance_km and distance > 0:
            rates[vehicle] = fuel / distance * 100
    if len(rates) < 2:
        return []
    fleet_median = median(rates.values())
    if fleet_median <= 0:
        return []
    outliers = []
    for vehicle, rate in rates.items():
        if rate > fleet_median * flag_ratio:
            distance, fuel = per_vehicle[vehicle]
            outliers.append(
                {
                    "vehicle": vehicle,
                    "distance_km": round(distance, 1),
                    "fuel_litres": round(fuel, 1),
                    "fuel_per_100km": round(rate, 2),
                    "fleet_median_per_100km": round(fleet_median, 2),
                    "pct_above_median": round((rate / fleet_median - 1) * 100, 1),
                }
            )
    outliers.sort(key=lambda item: item["fuel_per_100km"], reverse=True)
    return outliers


def _completed_fuel_by_vehicle(trips: list[Trip]) -> dict[str, tuple[float, float]]:
    """Completed distance/fuel totals per vehicle, for fuel rates."""
    totals: dict[str, tuple[float, float]] = {}
    for trip in trips:
        if trip.status != "completed":
            continue
        distance, fuel = totals.get(trip.vehicle, (0.0, 0.0))
        totals[trip.vehicle] = (distance + trip.distance_km, fuel + trip.fuel_litres)
    return totals


def build_fuel_history(
    current_trips: list[Trip],
    previous_trips: list[Trip],
    *,
    min_distance_km: float = FUEL_MIN_DISTANCE_KM,
    flag_ratio: float = FUEL_FLAG_RATIO,
) -> list[dict]:
    """Vehicles burning far more fuel than *they themselves* did before.

    The fleet-median check in :func:`_fuel_outliers` cannot tell a
    vehicle that has always been thirsty from one that suddenly got
    worse. This compares each vehicle with its own rate in the
    previous period's export — the same stateless ``--compare`` file,
    so nothing is stored between runs. A vehicle only takes part when
    it covered at least ``min_distance_km`` of completed trips in
    *both* periods and its previous rate was above 0; it is flagged
    when its current rate is more than ``flag_ratio`` times its own
    previous rate (the same 25% margin as the fleet check).
    """
    current = _completed_fuel_by_vehicle(current_trips)
    previous = _completed_fuel_by_vehicle(previous_trips)
    flagged = []
    for vehicle, (cur_distance, cur_fuel) in current.items():
        if vehicle not in previous:
            continue
        prev_distance, prev_fuel = previous[vehicle]
        if cur_distance < min_distance_km or prev_distance < min_distance_km:
            continue
        if cur_distance <= 0 or prev_distance <= 0:
            continue
        previous_rate = prev_fuel / prev_distance * 100
        if previous_rate <= 0:
            continue
        current_rate = cur_fuel / cur_distance * 100
        if current_rate > previous_rate * flag_ratio:
            flagged.append(
                {
                    "vehicle": vehicle,
                    "distance_km": round(cur_distance, 1),
                    "previous_distance_km": round(prev_distance, 1),
                    "fuel_per_100km": round(current_rate, 2),
                    "previous_fuel_per_100km": round(previous_rate, 2),
                    "pct_above_own_previous": round(
                        (current_rate / previous_rate - 1) * 100, 1
                    ),
                }
            )
    flagged.sort(key=lambda item: item["pct_above_own_previous"], reverse=True)
    return flagged


def build_summary(
    trips: list[Trip],
    maintenance: list[MaintenanceRecord] | None = None,
    *,
    fuel_min_distance_km: float = FUEL_MIN_DISTANCE_KM,
    fuel_flag_ratio: float = FUEL_FLAG_RATIO,
    long_trip_hours: float = LONG_TRIP_HOURS,
) -> Summary:
    if long_trip_hours <= 0:
        raise ValueError("long_trip_hours must be more than 0")
    summary = Summary(trips_total=len(trips))
    by_vehicle: Counter[str] = Counter()
    fuel_by_vehicle: dict[str, tuple[float, float]] = {}
    by_driver: dict[str, dict] = {}
    # Per-vehicle pace for the maintenance forecast: completed distance
    # and the distinct calendar days that vehicle actually ran on, so
    # the average is km per active day in the export supplied.
    pace_by_vehicle: dict[str, dict] = {}

    for trip in trips:
        by_vehicle[trip.vehicle] += 1
        driver_name = trip.driver.strip() or UNKNOWN_DRIVER
        driver_row = by_driver.setdefault(
            driver_name,
            {
                "driver": driver_name,
                "trips": 0,
                "trips_completed": 0,
                "trips_open": 0,
                "trips_cancelled": 0,
                "distance_km": 0.0,
                "fuel_litres": 0.0,
            },
        )
        driver_row["trips"] += 1
        if trip.status == "completed":
            summary.trips_completed += 1
            summary.distance_km += trip.distance_km
            summary.fuel_litres += trip.fuel_litres
            driver_row["trips_completed"] += 1
            driver_row["distance_km"] += trip.distance_km
            driver_row["fuel_litres"] += trip.fuel_litres
            distance, fuel = fuel_by_vehicle.get(trip.vehicle, (0.0, 0.0))
            fuel_by_vehicle[trip.vehicle] = (
                distance + trip.distance_km,
                fuel + trip.fuel_litres,
            )
            pace = pace_by_vehicle.setdefault(
                trip.vehicle, {"distance_km": 0.0, "days": set()}
            )
            pace["distance_km"] += trip.distance_km
            pace["days"].add(trip.started_at.date())
        elif trip.status == "cancelled":
            summary.trips_cancelled += 1
            driver_row["trips_cancelled"] += 1
        else:
            summary.trips_open += 1
            driver_row["trips_open"] += 1

        hours = trip.duration_hours
        if trip.status == "completed" and hours is None:
            summary.flags.append(f"{trip.trip_id}: completed but no end time")
        elif hours is not None and hours > long_trip_hours:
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
    # Per-driver totals: distance and fuel count completed trips only,
    # like the headline numbers, while the trip counts cover every
    # status so a driver with many cancellations is still visible.
    # Sorted by completed distance, then completed trips, then name,
    # so the order is stable and the heaviest workload comes first.
    for driver_row in by_driver.values():
        distance = driver_row["distance_km"]
        fuel = driver_row["fuel_litres"]
        driver_row["distance_km"] = round(distance, 1)
        driver_row["fuel_litres"] = round(fuel, 1)
        driver_row["fuel_per_100km"] = (
            round(fuel / distance * 100, 2) if distance > 0 else None
        )
    summary.drivers = sorted(
        by_driver.values(),
        key=lambda row: (-row["distance_km"], -row["trips_completed"], row["driver"]),
    )
    summary.fuel_outliers = _fuel_outliers(
        fuel_by_vehicle,
        min_distance_km=fuel_min_distance_km,
        flag_ratio=fuel_flag_ratio,
    )

    for record in maintenance or []:
        if record.state == "ok":
            continue
        # Maintenance forecast: at the vehicle's recent pace (completed
        # km per active day in this export), how many days until the
        # remaining km run out? No completed trips for the vehicle, or
        # zero distance, means no honest pace — the forecast stays None
        # instead of inventing a number. An overdue vehicle is due now.
        pace = pace_by_vehicle.get(record.vehicle)
        avg_daily_km = None
        estimated_days = None
        if pace and pace["days"] and pace["distance_km"] > 0:
            avg_daily_km = round(pace["distance_km"] / len(pace["days"]), 1)
            if record.km_remaining <= 0:
                estimated_days = 0.0
            else:
                estimated_days = round(record.km_remaining / avg_daily_km, 1)
        summary.maintenance.append(
            {
                "vehicle": record.vehicle,
                "state": record.state,
                "km_since_service": round(record.km_since_service),
                "km_remaining": round(record.km_remaining),
                "avg_daily_km": avg_daily_km,
                "estimated_days_until_due": estimated_days,
            }
        )
    summary.maintenance.sort(key=lambda item: item["km_remaining"])
    return summary


def _trend_metric(current, previous) -> dict:
    delta = None
    pct_change = None
    if current is not None and previous is not None:
        delta = round(current - previous, 2)
        if previous != 0:
            pct_change = round((current - previous) / previous * 100, 1)
    return {
        "current": current,
        "previous": previous,
        "delta": delta,
        "pct_change": pct_change,
    }


def build_trend(current: Summary, previous: Summary) -> dict:
    """Deltas between two summaries, for a stateless period comparison.

    The caller supplies the previous period's export explicitly (there is
    no database or stored history), builds its summary the same way, and
    this compares the headline numbers. ``pct_change`` is ``None`` when
    the previous value is 0, where a percentage would be meaningless.
    """
    return {
        "trips_total": _trend_metric(current.trips_total, previous.trips_total),
        "trips_completed": _trend_metric(
            current.trips_completed, previous.trips_completed
        ),
        "distance_km": _trend_metric(current.distance_km, previous.distance_km),
        "fuel_litres": _trend_metric(current.fuel_litres, previous.fuel_litres),
        "fuel_per_100km": _trend_metric(
            current.fuel_per_100km, previous.fuel_per_100km
        ),
    }


def _format_trend(label: str, metric: dict, unit: str = "", decimals: int = 1) -> str:
    current = metric["current"]
    previous = metric["previous"]
    if current is None or previous is None:
        return f"- {label}: n/a (missing in one period)"
    fmt = f",.{decimals}f"
    text = f"- {label}: {current:{fmt}}{unit} vs {previous:{fmt}}{unit}"
    if metric["delta"] is not None:
        text += f" ({metric['delta']:+{fmt}}{unit}"
        if metric["pct_change"] is not None:
            text += f", {metric['pct_change']:+.1f}%"
        text += ")"
    return text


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

    if summary.trend:
        lines += ["", "## Compared with previous period", ""]
        lines.append(
            _format_trend("Trips", summary.trend["trips_total"], decimals=0)
        )
        lines.append(
            _format_trend(
                "Trips completed", summary.trend["trips_completed"], decimals=0
            )
        )
        lines.append(
            _format_trend("Distance (completed)", summary.trend["distance_km"], " km")
        )
        lines.append(
            _format_trend("Fuel (completed)", summary.trend["fuel_litres"], " L")
        )
        lines.append(
            _format_trend(
                "Fuel use", summary.trend["fuel_per_100km"], " L/100 km", decimals=2
            )
        )

    if summary.busiest_vehicles:
        lines += ["", "## Busiest vehicles", ""]
        lines += [
            f"- {item['vehicle']}: {item['trips']} trip"
            f"{'s' if item['trips'] != 1 else ''}"
            for item in summary.busiest_vehicles
        ]

    if summary.drivers:
        lines += ["", "## By driver", ""]
        for item in summary.drivers:
            text = (
                f"- {item['driver']}: {item['trips']} trip"
                f"{'s' if item['trips'] != 1 else ''} "
                f"({item['trips_completed']} completed, {item['trips_open']} open, "
                f"{item['trips_cancelled']} cancelled), "
                f"{item['distance_km']:,.1f} km, {item['fuel_litres']:,.1f} L"
            )
            if item["fuel_per_100km"] is not None:
                text += f", {item['fuel_per_100km']} L/100 km"
            lines.append(text)

    if summary.fuel_outliers:
        lines += ["", "## Fuel outliers", ""]
        for item in summary.fuel_outliers:
            lines.append(
                f"- {item['vehicle']}: {item['fuel_per_100km']} L/100 km "
                f"({item['pct_above_median']}% above fleet median "
                f"{item['fleet_median_per_100km']} L/100 km, "
                f"{item['distance_km']:,.1f} km)"
            )

    if summary.fuel_history:
        lines += ["", "## Fuel vs own history", ""]
        for item in summary.fuel_history:
            lines.append(
                f"- {item['vehicle']}: {item['fuel_per_100km']} L/100 km "
                f"({item['pct_above_own_previous']}% above its own previous "
                f"{item['previous_fuel_per_100km']} L/100 km, "
                f"{item['distance_km']:,.1f} km)"
            )

    if summary.maintenance:
        lines += ["", "## Maintenance watch", ""]
        for item in summary.maintenance:
            text = (
                f"- {item['vehicle']}: {item['state']}, "
                f"{item['km_since_service']:,} km since service "
                f"({item['km_remaining']:,} km remaining)"
            )
            # Older summaries (or hand-built ones) may not carry the
            # forecast fields at all, so read them defensively.
            avg_daily = item.get("avg_daily_km")
            estimated = item.get("estimated_days_until_due")
            if avg_daily is not None and estimated is not None:
                if estimated == 0:
                    text += f"; due now at recent pace {avg_daily:,.1f} km/day"
                else:
                    text += (
                        f"; ~{estimated:g} day"
                        f"{'s' if estimated != 1 else ''} until due at "
                        f"recent pace {avg_daily:,.1f} km/day"
                    )
            lines.append(text)

    if summary.flags:
        lines += ["", "## Needs a look", ""]
        lines += [f"- {flag}" for flag in summary.flags]

    if errors:
        lines += ["", "## Rows skipped while loading", ""]
        lines += [f"- {error}" for error in errors]

    return "\n".join(lines) + "\n"


def render_html(summary: Summary, errors: list[str] | None = None) -> str:
    """Standalone HTML version of the daily summary, for emailing.

    One self-contained document: inline CSS only, no scripts and no
    external assets, so it can be attached to or pasted into an email
    and opened offline. Every value from the export is escaped, because
    driver and vehicle names are free text in the ERP and must never
    be able to inject markup into a page the ops group opens.
    """
    from html import escape

    def esc(value) -> str:
        return escape(str(value), quote=True)

    def num(value, decimals: int = 1) -> str:
        return f"{value:,.{decimals}f}"

    parts: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>Daily operations summary</title>",
        "<style>",
        "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;"
        "margin:2rem auto;max-width:52rem;padding:0 1rem;color:#1a1a1a}",
        "h1{font-size:1.5rem}h2{font-size:1.15rem;margin-top:1.75rem}",
        "table{border-collapse:collapse;width:100%;margin:.5rem 0}",
        "th,td{border:1px solid #ccc;padding:.35rem .6rem;text-align:left}",
        "th{background:#f0f0f0}td.num,th.num{text-align:right}",
        ".headline{font-size:1.05rem;line-height:1.6}",
        "</style>",
        "</head>",
        "<body>",
        "<h1>Daily operations summary</h1>",
        '<p class="headline">'
        f"Trips: {summary.trips_total} ({summary.trips_completed} completed, "
        f"{summary.trips_open} open, {summary.trips_cancelled} cancelled)<br>"
        f"Distance (completed): {num(summary.distance_km)} km<br>"
        f"Fuel (completed): {num(summary.fuel_litres)} L",
    ]
    if summary.fuel_per_100km is not None:
        parts[-1] += f"<br>Fuel use: {summary.fuel_per_100km} L/100 km"
    parts[-1] += "</p>"

    if summary.trend:
        parts += ["<h2>Compared with previous period</h2>", "<ul>"]
        labels = [
            ("Trips", "trips_total", "", 0),
            ("Trips completed", "trips_completed", "", 0),
            ("Distance (completed)", "distance_km", " km", 1),
            ("Fuel (completed)", "fuel_litres", " L", 1),
            ("Fuel use", "fuel_per_100km", " L/100 km", 2),
        ]
        for label, key, unit, decimals in labels:
            metric = summary.trend[key]
            if metric["current"] is None or metric["previous"] is None:
                parts.append(f"<li>{esc(label)}: n/a (missing in one period)</li>")
                continue
            text = (
                f"{esc(label)}: {num(metric['current'], decimals)}{unit} vs "
                f"{num(metric['previous'], decimals)}{unit}"
            )
            if metric["delta"] is not None:
                text += f" ({metric['delta']:+,.{decimals}f}{unit}"
                if metric["pct_change"] is not None:
                    text += f", {metric['pct_change']:+.1f}%"
                text += ")"
            parts.append(f"<li>{text}</li>")
        parts.append("</ul>")

    if summary.busiest_vehicles:
        parts += ["<h2>Busiest vehicles</h2>", "<ul>"]
        for item in summary.busiest_vehicles:
            plural = "s" if item["trips"] != 1 else ""
            parts.append(f"<li>{esc(item['vehicle'])}: {item['trips']} trip{plural}</li>")
        parts.append("</ul>")

    if summary.drivers:
        parts += [
            "<h2>By driver</h2>",
            "<table>",
            "<tr><th>Driver</th><th class=\"num\">Trips</th>"
            "<th class=\"num\">Completed</th><th class=\"num\">Open</th>"
            "<th class=\"num\">Cancelled</th><th class=\"num\">Distance (km)</th>"
            "<th class=\"num\">Fuel (L)</th><th class=\"num\">Fuel use (L/100 km)</th></tr>",
        ]
        for item in summary.drivers:
            rate = item["fuel_per_100km"] if item["fuel_per_100km"] is not None else "—"
            parts.append(
                f"<tr><td>{esc(item['driver'])}</td>"
                f"<td class=\"num\">{item['trips']}</td>"
                f"<td class=\"num\">{item['trips_completed']}</td>"
                f"<td class=\"num\">{item['trips_open']}</td>"
                f"<td class=\"num\">{item['trips_cancelled']}</td>"
                f"<td class=\"num\">{num(item['distance_km'])}</td>"
                f"<td class=\"num\">{num(item['fuel_litres'])}</td>"
                f"<td class=\"num\">{rate}</td></tr>"
            )
        parts.append("</table>")

    if summary.fuel_outliers:
        parts += ["<h2>Fuel outliers</h2>", "<ul>"]
        for item in summary.fuel_outliers:
            parts.append(
                f"<li>{esc(item['vehicle'])}: {item['fuel_per_100km']} L/100 km "
                f"({item['pct_above_median']}% above fleet median "
                f"{item['fleet_median_per_100km']} L/100 km, "
                f"{num(item['distance_km'])} km)</li>"
            )
        parts.append("</ul>")

    if summary.fuel_history:
        parts += ["<h2>Fuel vs own history</h2>", "<ul>"]
        for item in summary.fuel_history:
            parts.append(
                f"<li>{esc(item['vehicle'])}: {item['fuel_per_100km']} L/100 km "
                f"({item['pct_above_own_previous']}% above its own previous "
                f"{item['previous_fuel_per_100km']} L/100 km, "
                f"{num(item['distance_km'])} km)</li>"
            )
        parts.append("</ul>")

    if summary.maintenance:
        parts += ["<h2>Maintenance watch</h2>", "<ul>"]
        for item in summary.maintenance:
            text = (
                f"{esc(item['vehicle'])}: {esc(item['state'])}, "
                f"{item['km_since_service']:,} km since service "
                f"({item['km_remaining']:,} km remaining)"
            )
            avg_daily = item.get("avg_daily_km")
            estimated = item.get("estimated_days_until_due")
            if avg_daily is not None and estimated is not None:
                if estimated == 0:
                    text += f"; due now at recent pace {num(avg_daily)} km/day"
                else:
                    plural = "s" if estimated != 1 else ""
                    text += (
                        f"; ~{estimated:g} day{plural} until due at "
                        f"recent pace {num(avg_daily)} km/day"
                    )
            parts.append(f"<li>{text}</li>")
        parts.append("</ul>")

    if summary.flags:
        parts += ["<h2>Needs a look</h2>", "<ul>"]
        parts += [f"<li>{esc(flag)}</li>" for flag in summary.flags]
        parts.append("</ul>")

    if errors:
        parts += ["<h2>Rows skipped while loading</h2>", "<ul>"]
        parts += [f"<li>{esc(error)}</li>" for error in errors]
        parts.append("</ul>")

    parts += ["</body>", "</html>"]
    return "\n".join(parts) + "\n"
