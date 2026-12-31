"""Trip and maintenance loading and validation, from CSV or an ERP API.

The exports I work with are rarely clean: blank cells, duplicate trip ids
after a re-export, numbers with commas in them. This module is strict about
the fields the report depends on and collects row errors instead of dying on
the first bad line, so one broken row does not block the morning report.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class Trip:
    trip_id: str
    driver: str
    vehicle: str
    started_at: datetime
    ended_at: datetime | None
    distance_km: float
    fuel_litres: float
    status: str

    @property
    def duration_hours(self) -> float | None:
        if self.ended_at is None:
            return None
        return (self.ended_at - self.started_at).total_seconds() / 3600


# A vehicle counts as due soon once it is within this many km of its
# service interval. Configurable via --maintenance-due-soon-km.
DUE_SOON_KM = 500.0


@dataclass(frozen=True)
class MaintenanceRecord:
    vehicle: str
    current_km: float
    last_service_km: float
    interval_km: float
    due_soon_km: float = DUE_SOON_KM

    @property
    def km_since_service(self) -> float:
        return self.current_km - self.last_service_km

    @property
    def km_remaining(self) -> float:
        return self.interval_km - self.km_since_service

    @property
    def state(self) -> str:
        if self.km_remaining < 0:
            return "overdue"
        if self.km_remaining <= self.due_soon_km:
            return "due-soon"
        return "ok"


def _number(raw) -> float:
    # CSV values arrive as strings; API records may already be numbers
    # (or null, which means the same as a blank CSV cell).
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    return float(str(raw).replace(",", "").strip() or 0)


def _text(raw) -> str:
    if raw is None:
        return ""
    return str(raw).strip()


def resolve_timezone(name: str) -> ZoneInfo:
    """Look up an IANA timezone name (``Asia/Riyadh``, ``UTC``, ...)."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone: {name!r}") from exc


def _moment(raw, tz: tzinfo | None = None) -> datetime:
    # Exports come in both "2026-12-01 06:30" and ISO form depending on
    # which screen they were pulled from.
    text = str(raw).strip().replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    if tz is None:
        # Default, historical behaviour: timestamps are taken as-is.
        return moment
    if moment.tzinfo is None:
        # A naive timestamp is read as wall-clock time in ``tz``.
        return moment.replace(tzinfo=tz)
    # An offset-aware timestamp names an absolute instant; express it
    # in ``tz`` so date filtering uses that zone's calendar day.
    return moment.astimezone(tz)


TRIP_FIELDS = {"trip_id", "driver", "vehicle", "started_at", "distance_km", "status"}


def _parse_trip_rows(
    labelled_rows, *, tz: tzinfo | None = None
) -> tuple[list[Trip], list[str]]:
    """Turn ``(label, row-dict)`` pairs into trips, collecting row errors.

    Shared by the CSV loader (labels are ``line N``) and the API loader
    (labels are ``record N``), so both inputs get exactly the same
    validation, duplicate handling and error wording.
    """
    trips: list[Trip] = []
    errors: list[str] = []
    seen: set[str] = set()

    for label, row in labelled_rows:
        if not isinstance(row, dict):
            errors.append(f"{label}: not an object, skipped")
            continue
        missing = TRIP_FIELDS - set(row)
        if missing:
            errors.append(
                f"{label}: missing fields: {', '.join(sorted(missing))}, skipped"
            )
            continue
        trip_id = _text(row.get("trip_id"))
        if not trip_id:
            errors.append(f"{label}: blank trip_id, skipped")
            continue
        if trip_id in seen:
            errors.append(f"{label}: duplicate trip_id {trip_id}, skipped")
            continue
        try:
            ended_raw = _text(row.get("ended_at"))
            trip = Trip(
                trip_id=trip_id,
                driver=_text(row.get("driver")),
                vehicle=_text(row.get("vehicle")),
                started_at=_moment(row["started_at"], tz),
                ended_at=_moment(ended_raw, tz) if ended_raw else None,
                distance_km=_number(row.get("distance_km")),
                fuel_litres=_number(row.get("fuel_litres")),
                status=_text(row.get("status")).lower(),
            )
        except (TypeError, ValueError) as exc:
            errors.append(f"{label}: {exc}")
            continue
        if trip.distance_km < 0 or trip.fuel_litres < 0:
            errors.append(f"{label}: negative distance/fuel for {trip_id}")
            continue
        seen.add(trip_id)
        trips.append(trip)

    return trips, errors


def load_trips(
    path: str | Path, *, tz: tzinfo | None = None
) -> tuple[list[Trip], list[str]]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = TRIP_FIELDS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"missing columns: {', '.join(sorted(missing))}")
        rows = [(f"line {line}", row) for line, row in enumerate(reader, start=2)]

    return _parse_trip_rows(rows, tz=tz)


def load_trips_from_records(
    records, *, tz: tzinfo | None = None
) -> tuple[list[Trip], list[str]]:
    """Build trips from API records (a list of JSON objects).

    Each record uses the same field names as the trips CSV columns;
    numbers may be real JSON numbers and ``ended_at`` may be null.
    Bad records are collected as ``record N: ...`` errors, exactly like
    bad CSV rows, instead of failing the whole report.
    """
    if not isinstance(records, list):
        raise ValueError("API response must be a list of trip records")
    rows = [(f"record {index}", record) for index, record in enumerate(records, start=1)]
    return _parse_trip_rows(rows, tz=tz)


def load_trips_from_api_payload(
    payload, *, tz: tzinfo | None = None
) -> tuple[list[Trip], list[str]]:
    """Accept a bare list of records or an envelope ``{"trips": [...]}``."""
    if isinstance(payload, dict):
        if "trips" not in payload:
            raise ValueError(
                'API response object has no "trips" list; expected a list '
                'of trip records or an object like {"trips": [...]}'
            )
        payload = payload["trips"]
    return load_trips_from_records(payload, tz=tz)


def filter_trips(
    trips: list[Trip],
    *,
    on_date: date | None = None,
    since: date | None = None,
) -> list[Trip]:
    """Keep only trips that started on / after the requested date(s).

    Filtering is by the calendar date of ``started_at``, so a trip that
    starts at 23:59 on the requested day counts for that day, and a trip
    that starts the day before does not — even if it ended after midnight.
    When the trips were loaded with a ``tz``, ``started_at`` is already
    expressed in that zone, so the calendar date is that zone's date.
    ``on_date`` and ``since`` are alternatives; passing both is an error.
    With neither, the trips are returned unchanged.
    """
    if on_date is not None and since is not None:
        raise ValueError("pass either on_date or since, not both")
    if on_date is not None:
        return [trip for trip in trips if trip.started_at.date() == on_date]
    if since is not None:
        return [trip for trip in trips if trip.started_at.date() >= since]
    return list(trips)


def load_maintenance(
    path: str | Path, *, due_soon_km: float = DUE_SOON_KM
) -> tuple[list[MaintenanceRecord], list[str]]:
    if due_soon_km < 0:
        raise ValueError("due_soon_km must be 0 or more")
    records: list[MaintenanceRecord] = []
    errors: list[str] = []

    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for line, row in enumerate(reader, start=2):
            try:
                record = MaintenanceRecord(
                    vehicle=(row.get("vehicle") or "").strip(),
                    current_km=_number(row.get("current_km") or "0"),
                    last_service_km=_number(row.get("last_service_km") or "0"),
                    interval_km=_number(row.get("interval_km") or "10000"),
                    due_soon_km=due_soon_km,
                )
            except (TypeError, ValueError) as exc:
                errors.append(f"line {line}: {exc}")
                continue
            if not record.vehicle or record.interval_km <= 0:
                errors.append(f"line {line}: bad vehicle or interval, skipped")
                continue
            records.append(record)

    return records, errors
