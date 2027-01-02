# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/): the version in
`pyproject.toml` and `ops_automation.__version__` always match, and a test
checks that they cannot drift apart.

## [Unreleased]

### Added

- Per-vehicle fuel baseline from its own history, statelessly: with
  `--compare`, a vehicle more than 25% above its own fuel rate in the
  previous period's export is listed under "Fuel vs own history" in
  the Markdown and HTML reports, as `fuel_history` in JSON and in the
  webhook payload. A vehicle needs at least 100 km of completed trips
  in both periods and a previous rate above 0, so new vehicles and
  periods with no fuel recorded get no invented baseline. No history
  is stored — the previous export is the whole baseline (2027-01-02).
- Paginated ERP API fetching: `--api-url` now follows a paginated
  endpoint to its last page and merges every page's records before
  validation, instead of silently reporting only the first page.
  Both envelope conventions are supported — `{"trips": [...],
  "next": URL}` (`null` on the last page, relative links resolved)
  and `{"trips": [...], "page": N, "total_pages": M}` (the `page`
  query parameter is advanced, other parameters preserved). A page
  that changes shape, a cycling `next` link, invalid pagination
  fields, or more than 100 pages exits 2 rather than reporting a
  partial period. Single-page responses are unchanged (2027-01-01).
- ERP REST API input: `report` and `notify` accept `--api-url URL` in
  place of the trips CSV path. The endpoint returns JSON — a list of
  trip records with the CSV column names, or a `{"trips": [...]}` object
  — and the records pass through the same validation, date/timezone
  filtering, thresholds and `--strict` handling as CSV rows, with bad
  records listed as `record N: ...`. The bearer token comes from
  `OPS_API_TOKEN`; fetch failures (unreachable, 4xx, non-JSON) exit 2
  rather than reporting an empty day. Fictional sample payload in
  `examples/trips-api.json` (2026-12-31).
- HTML report output: `report --format html` renders the same summary
  as a standalone HTML document (inline CSS only, no scripts or
  external assets) for emailing to the ops group, with every section
  the Markdown report has and all export values escaped so free-text
  driver/vehicle names cannot inject markup (2026-12-30).
- Driver-level summary: a "By driver" section in the Markdown report,
  `drivers` in the JSON output and in the webhook payload, with trips by
  status, completed distance and fuel, and fuel use per driver, sorted
  by completed distance. Blank drivers are grouped as
  "(no driver recorded)" (2026-12-28).
- Maintenance forecast: each vehicle on the maintenance watch gains
  `avg_daily_km` (completed km per day it ran in the trips export) and
  `estimated_days_until_due` (remaining km at that pace, 0 when
  overdue) in the Markdown report, the JSON output and the webhook
  payload. Both are null when the vehicle has no completed trips in
  the export, so no pace is invented (2026-12-29).

## [0.3.0] - 2026-12-27

A week of daily improvements to the daily operations summary, released
together. Defaults are unchanged throughout, so existing cron jobs behave
exactly as before unless a new option is added.

### Added

- Per-vehicle fuel-use flags: vehicles more than 25% above the fleet
  median L/100 km are listed under "Fuel outliers" in the Markdown and
  JSON reports and in the webhook payload, provided they covered at
  least 100 km of completed trips and at least two vehicles are
  eligible (2026-12-20).
- Configurable thresholds on `report` and `notify`:
  `--long-trip-hours` (default 12) and `--maintenance-due-soon-km`
  (default 500), with validation and a runbook tuning section
  (2026-12-21).
- Date filtering on `report` and `notify`: `--date YYYY-MM-DD` keeps
  trips that started on that day and `--since YYYY-MM-DD` keeps that
  day and later; the two options are mutually exclusive (2026-12-23).
- Week-over-week trend: `--compare PREVIOUS.csv` on `report` and
  `notify` adds a "Compared with previous period" section (trips,
  completed trips, distance, fuel and fuel use, each as a delta with a
  percentage change, omitted when the previous value is 0), the same
  numbers under `trend` in JSON and in the webhook payload, plus the
  fictional sample export `examples/trips-previous.csv` (2026-12-24).
- Timezone handling: `--tz TIMEZONE` (an IANA name) on `report` and
  `notify` reads naive timestamps as wall-clock time in that zone and
  converts offset-aware timestamps into it, so `--date`/`--since` use
  that zone's calendar day; the same zone applies to the `--compare`
  export, and unknown zone names are rejected before the report runs
  (2026-12-25).
- `--strict` on `report` and `notify` (it already existed on
  `validate`): exit code 1 when any input row was skipped, and
  `notify --strict` does not call the webhook on bad rows (2026-12-26).
- This changelog, seeded from the changes above.

### Changed

- Exit codes are now documented and consistent across all commands:
  0 for success, 1 for `--strict` row problems or a failed webhook
  call, and 2 for bad arguments or an unreadable/malformed input file.
  They are stated in `--help`, the README and the runbook, which also
  gained an "Alerting on failure" section (2026-12-26).

## [0.2.0] - 2026-12-19

### Added

- Initial public release: `report` (Markdown or JSON daily operations
  summary from trips and maintenance CSV exports, with rows that need
  a human look and skipped rows listed instead of crashing the run),
  `validate` (with `--strict`), and `notify` (webhook posting with a
  `--dry-run` preview and an optional `OPS_WEBHOOK_TOKEN` bearer
  token), plus fictional sample data in `examples/`, a Dockerfile,
  and CI on Python 3.11 and 3.12.
