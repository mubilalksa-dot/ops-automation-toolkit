"""Command line entry point: `ops-auto`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

from .alerts import alert_payload
from .api_client import ApiError, fetch_trips, post_json
from .ingest import (
    DUE_SOON_KM,
    filter_trips,
    load_maintenance,
    load_trips,
    load_trips_from_api_payload,
    resolve_timezone,
)
from .report import (
    LONG_TRIP_HOURS,
    build_fuel_history,
    build_summary,
    build_trend,
    render_html,
    render_markdown,
)


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return value


def _non_negative_float(raw: str) -> float:
    value = float(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def _date_arg(raw: str):
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(
            "must be a date in YYYY-MM-DD form"
        ) from None


def _tz_arg(raw: str):
    try:
        return resolve_timezone(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"unknown timezone {raw!r} (use an IANA name such as Asia/Riyadh or UTC)"
        ) from None


def _add_tz_arg(parser) -> None:
    parser.add_argument(
        "--tz",
        type=_tz_arg,
        default=None,
        metavar="TIMEZONE",
        help="interpret export timestamps in this IANA timezone "
        "(e.g. Asia/Riyadh); naive timestamps are read as wall-clock "
        "time there and offset-aware ones are converted to it, so "
        "--date/--since use that zone's calendar day "
        "(default: timestamps are taken as-is)",
    )


def _add_strict_arg(parser) -> None:
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 if any input row was skipped as bad, instead of "
        "reporting the good rows and exiting 0 (for cron/n8n jobs that "
        "must alert on a dirty export)",
    )


def _add_date_args(parser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--date",
        type=_date_arg,
        default=None,
        metavar="YYYY-MM-DD",
        help="only include trips that started on this date",
    )
    group.add_argument(
        "--since",
        type=_date_arg,
        default=None,
        metavar="YYYY-MM-DD",
        help="only include trips that started on or after this date",
    )


def _add_threshold_args(parser) -> None:
    parser.add_argument(
        "--long-trip-hours",
        type=_positive_float,
        default=LONG_TRIP_HOURS,
        help=(
            "flag trips longer than this many hours "
            f"(default: {LONG_TRIP_HOURS:g})"
        ),
    )
    parser.add_argument(
        "--maintenance-due-soon-km",
        type=_non_negative_float,
        default=DUE_SOON_KM,
        help=(
            "list a vehicle as due soon once it is within this many km "
            f"of its service interval (default: {DUE_SOON_KM:g})"
        ),
    )


def _add_api_arg(parser) -> None:
    parser.add_argument(
        "--api-url",
        metavar="URL",
        default=None,
        help="fetch trips as JSON from this ERP REST endpoint instead of "
        "a CSV file (a list of records with the CSV column names, or an "
        'object like {"trips": [...]}); a paginated endpoint is followed '
        "to its last page (a 'next' link, or page/total_pages) so the "
        "report covers the whole period; the bearer token, if any, comes "
        "from the OPS_API_TOKEN environment variable. Cannot be combined "
        "with a trips CSV path",
    )


def _load_trips_source(args, tz):
    api_url = getattr(args, "api_url", None)
    trips_path = getattr(args, "trips", None)
    if trips_path and api_url:
        raise ValueError("pass either a trips CSV path or --api-url, not both")
    if api_url:
        try:
            payload = fetch_trips(api_url, token=os.environ.get("OPS_API_TOKEN"))
        except ApiError as exc:
            # An unreachable/misbehaving API means the command could not
            # run at all, like an unreadable input file: exit code 2.
            raise ValueError(str(exc)) from exc
        return load_trips_from_api_payload(payload, tz=tz)
    if not trips_path:
        raise ValueError("a trips CSV path or --api-url is required")
    return load_trips(trips_path, tz=tz)


def _load(args):
    tz = getattr(args, "tz", None)
    trips, errors = _load_trips_source(args, tz)
    trips = filter_trips(
        trips,
        on_date=getattr(args, "date", None),
        since=getattr(args, "since", None),
    )
    maintenance = []
    if args.maintenance:
        maintenance, maint_errors = load_maintenance(
            args.maintenance,
            due_soon_km=getattr(args, "maintenance_due_soon_km", DUE_SOON_KM),
        )
        errors += maint_errors
    summary = build_summary(
        trips,
        maintenance,
        long_trip_hours=getattr(args, "long_trip_hours", LONG_TRIP_HOURS),
    )
    compare_path = getattr(args, "compare", None)
    if compare_path:
        # The previous period is used exactly as supplied: it is the
        # caller's chosen comparison export, so the current period's
        # --date/--since filter does not apply to it.
        previous_trips, previous_errors = load_trips(compare_path, tz=tz)
        errors += [f"previous period: {error}" for error in previous_errors]
        previous_summary = build_summary(
            previous_trips,
            long_trip_hours=getattr(args, "long_trip_hours", LONG_TRIP_HOURS),
        )
        summary.trend = build_trend(summary, previous_summary)
        # Own-history fuel baseline: the same previous export also says
        # what each vehicle used to burn, so a vehicle that got worse
        # against itself is flagged even if the whole fleet moved too.
        summary.fuel_history = build_fuel_history(trips, previous_trips)
    return summary, errors


def cmd_report(args) -> int:
    summary, errors = _load(args)
    if args.format == "json":
        text = json.dumps({"summary": summary.to_dict(), "errors": errors}, indent=2)
    elif args.format == "html":
        text = render_html(summary, errors)
    else:
        text = render_markdown(summary, errors)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
        print(f"wrote {args.out}")
    else:
        print(text, end="" if text.endswith("\n") else "\n")
    if errors and getattr(args, "strict", False):
        print(
            f"strict mode: {len(errors)} row problem(s) found, exiting 1",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_validate(args) -> int:
    trips, errors = load_trips(args.trips)
    print(f"{len(trips)} trips loaded, {len(errors)} row problem(s)")
    for error in errors:
        print(f"  {error}")
    return 1 if errors and args.strict else 0


def cmd_notify(args) -> int:
    summary, errors = _load(args)
    if errors and getattr(args, "strict", False) and not args.dry_run:
        # Strict mode: do not post a summary built from a dirty export;
        # a misleading "all fine" alert is worse than no alert. The
        # caller (cron/n8n) sees exit 1 and can raise the failure itself.
        print(
            f"strict mode: {len(errors)} row problem(s) found, "
            "webhook not called, exiting 1",
            file=sys.stderr,
        )
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return 1
    payload = alert_payload(summary)
    token = os.environ.get("OPS_WEBHOOK_TOKEN")
    try:
        result = post_json(args.webhook, payload, token=token, dry_run=args.dry_run)
    except ApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.dry_run:
        print("dry run, payload that would be sent:")
        print(result.body)
    else:
        print(f"webhook answered {result.status} after {result.attempts} attempt(s)")
    if errors and getattr(args, "strict", False):
        print(
            f"strict mode: {len(errors)} row problem(s) found, exiting 1",
            file=sys.stderr,
        )
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ops-auto",
        description="Fleet/ERP operations reporting from CSV exports or an ERP API.",
        epilog="exit codes (all commands): 0 = success; 1 = --strict found "
        "bad input rows, or the webhook call failed; 2 = the command "
        "could not run at all (bad arguments, unreadable or malformed "
        "input, or an unreachable/misbehaving --api-url endpoint). "
        "Without --strict, skipped rows are listed in the "
        "report and the exit code stays 0.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    report = sub.add_parser("report", help="build the daily summary")
    report.add_argument(
        "trips", nargs="?", help="trips CSV export (omit when --api-url is used)"
    )
    _add_api_arg(report)
    report.add_argument("--maintenance", help="maintenance CSV export")
    report.add_argument(
        "--format", choices=["markdown", "json", "html"], default="markdown"
    )
    report.add_argument("--out", help="write to this file instead of stdout")
    report.add_argument(
        "--compare",
        metavar="PREVIOUS_CSV",
        help="previous period's trips CSV; adds deltas for trips, "
        "distance and fuel use",
    )
    _add_date_args(report)
    _add_threshold_args(report)
    _add_tz_arg(report)
    _add_strict_arg(report)
    report.set_defaults(func=cmd_report)

    validate = sub.add_parser("validate", help="check an export before reporting")
    validate.add_argument("trips", help="trips CSV export")
    validate.add_argument("--strict", action="store_true", help="exit 1 on any bad row")
    validate.set_defaults(func=cmd_validate)

    notify = sub.add_parser("notify", help="send the summary to a webhook")
    notify.add_argument(
        "trips", nargs="?", help="trips CSV export (omit when --api-url is used)"
    )
    _add_api_arg(notify)
    notify.add_argument("--maintenance", help="maintenance CSV export")
    notify.add_argument("--webhook", required=True, help="webhook URL (n8n, Slack, ...)")
    notify.add_argument("--dry-run", action="store_true", help="print payload, send nothing")
    notify.add_argument(
        "--compare",
        metavar="PREVIOUS_CSV",
        help="previous period's trips CSV; includes trend deltas in the payload",
    )
    _add_date_args(notify)
    _add_threshold_args(notify)
    _add_tz_arg(notify)
    _add_strict_arg(notify)
    notify.set_defaults(func=cmd_notify)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
