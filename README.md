# ops-automation-toolkit

Small Python tools I use to turn fleet / ERP CSV exports into a daily
operations summary, instead of cleaning the same spreadsheet by hand every
morning.

It reads a trips export — a CSV file, or the same records as JSON from
the ERP's REST API with `--api-url` — and optionally a maintenance
export, checks the
rows, and produces a short report: completed/open/cancelled trips, distance
and fuel, the busiest vehicles, vehicles due or overdue for service, and a
list of rows that need a human look — long trips, completed trips with no
end time, distance with no fuel entry, that sort of thing.

The report also breaks the same day down by driver: trips by status,
completed distance and fuel, and each driver's fuel use, sorted by
completed distance so the heaviest workload comes first. A row with a
blank driver is grouped as "(no driver recorded)" instead of vanishing.
Distance and fuel count completed trips only, like the headline numbers,
while the trip counts cover every status — so a driver with many open or
cancelled trips is still visible. The same table is in the JSON output
(under `drivers`) and in the webhook payload, so n8n can route a
per-driver summary without re-reading the CSV.

Vehicles on the maintenance watch also get a forecast: at the pace the
vehicle actually ran at in the trips export — completed km per day it
ran — the report estimates how many days are left before its remaining
km run out (`avg_daily_km` and `estimated_days_until_due` in JSON and
the webhook payload; an overdue vehicle is 0, due now). That turns
"350 km remaining" into "about a day left at the current pace", which
is what decides whether the workshop booking is urgent. A vehicle with
no completed trips in the export gets no forecast rather than an
invented number.

Per vehicle, the report also compares fuel use against the fleet median:
a vehicle more than 25% above the median is listed under "Fuel outliers",
provided it covered at least 100 km of completed trips — so one short trip
cannot flag a vehicle. That is the check that catches a slow leak or a
vehicle that is suddenly drinking fuel, which one fleet-wide average hides.

When `--compare` supplies the previous period's export, each vehicle is
also compared with *itself*: a vehicle more than 25% above its own
previous rate is listed under "Fuel vs own history" (`fuel_history` in
JSON and the webhook payload). That catches a vehicle that got worse
even when the whole fleet moved with it — and stays quiet about a
vehicle that has always been thirsty but is no worse than before. A
vehicle only takes part when it covered at least 100 km of completed
trips in both periods and its previous rate was above 0, so a new
vehicle or a period with no fuel recorded gets no invented baseline.

The summary can be printed as Markdown or JSON, rendered as a standalone
HTML page for emailing to the ops group, or posted to a webhook, so
it drops into an n8n workflow (or Slack/Teams) without much glue code.

No third-party dependencies. Python 3.11+ standard library only, because
this usually runs on a small VM or a spare office machine where I do not
want to fight with package installs.

## What changed in 0.3.0

The current release is 0.3.0 (2026-12-27). Since 0.2.0 the report gained
per-vehicle fuel-outlier flags, configurable `--long-trip-hours` and
`--maintenance-due-soon-km` thresholds, `--date`/`--since` filtering,
a `--compare` week-over-week trend, `--tz` timezone handling, and
`--strict` with one documented exit-code contract across all commands.
Defaults are unchanged, so existing cron jobs behave as before. The full
list, with dates, is in [CHANGELOG.md](CHANGELOG.md).

## Quick start

```bash
git clone https://github.com/mubilalksa-dot/ops-automation-toolkit.git
cd ops-automation-toolkit
pip install -e .

ops-auto report examples/trips.csv --maintenance examples/maintenance.csv
```

Output (sample data in `examples/`, all fictional):

```text
# Daily operations summary

- Trips: 7 (5 completed, 1 open, 1 cancelled)
- Distance (completed): 1,895.0 km
- Fuel (completed): 396.0 L
- Fuel use: 20.9 L/100 km
...
```

## Commands

```bash
# Markdown report to stdout, or --out report.md
ops-auto report trips.csv --maintenance maintenance.csv

# Same thing as JSON, for another script to consume
ops-auto report trips.csv --format json

# Standalone HTML page (inline CSS, no scripts or external assets),
# ready to attach to an email for the ops group
ops-auto report trips.csv --maintenance maintenance.csv \
  --format html --out report.html

# Check an export first; --strict exits non-zero if any row is bad
ops-auto validate trips.csv --strict

# Same --strict on report/notify: exit 1 if any row was skipped, so a
# cron or n8n job can alert on a dirty export instead of trusting it
# (notify --strict does not call the webhook at all on bad rows)
ops-auto report trips.csv --strict
ops-auto notify trips.csv --webhook https://your-n8n.example/webhook/ops-daily --strict

# Flag trips over 8 hours instead of 12, and warn about service
# 1,000 km ahead instead of 500 km (both work on notify too)
ops-auto report trips.csv --maintenance maintenance.csv \
  --long-trip-hours 8 --maintenance-due-soon-km 1000

# One day out of a multi-day export, without editing the CSV first
# (--since YYYY-MM-DD keeps that day and everything after it instead;
# the two options cannot be combined, and both work on notify too)
ops-auto report trips.csv --date 2026-12-01

# Compare with the previous period's export: deltas for trips,
# distance and fuel use, with no database or stored history
# (works on notify too; the previous CSV is used exactly as given)
ops-auto report trips.csv --compare trips-previous.csv

# Read the export's timestamps in a named timezone, so an export
# stamped in UTC is dated by the local calendar day (notify too)
ops-auto report trips.csv --tz Asia/Riyadh --date 2026-12-01

# Post the summary to a webhook (n8n example in examples/)
ops-auto notify trips.csv --maintenance maintenance.csv \
  --webhook https://your-n8n.example/webhook/ops-daily

# See the payload without sending anything
ops-auto notify trips.csv --webhook https://example.invalid --dry-run

# Or skip the CSV export entirely and read trips from the ERP's REST
# API instead (same report; the CSV path is simply omitted)
ops-auto report --api-url https://your-erp.example/api/trips \
  --maintenance maintenance.csv
```

If the webhook needs a bearer token, set `OPS_WEBHOOK_TOKEN` in the
environment. Nothing secret is read from files or command-line arguments,
so tokens do not end up in shell history.

## Input format

Trips CSV — required columns:

| Column | Notes |
| --- | --- |
| `trip_id` | duplicates are skipped and reported |
| `driver` | free text |
| `vehicle` | plate or fleet id, free text |
| `started_at` | `2026-12-01 06:30` or ISO format |
| `ended_at` | may be blank for open trips |
| `distance_km` | thousands separators are fine (`1,240`) |
| `fuel_litres` | may be blank/0, flagged if distance was recorded |
| `status` | `completed`, `cancelled`, anything else counts as open |

Maintenance CSV: `vehicle,current_km,last_service_km,interval_km`.
Vehicles within 500 km of their service interval are listed as due soon,
past it as overdue. That window is configurable with
`--maintenance-due-soon-km`. Each listed vehicle also carries a forecast
when the trips export gives it a pace: `avg_daily_km` is its completed
distance divided by the distinct days it ran in that export, and
`estimated_days_until_due` is the remaining km divided by that pace
(0 for overdue). Both are `null` when the vehicle has no completed
trips in the export. The pace is only as recent as the export supplied
— pass a multi-day export for a steadier average.

Two thresholds that used to be fixed in the code are now options on
`report` and `notify`, with the old values as defaults, so existing cron
jobs behave exactly as before:

| Option | Default | What it controls |
| --- | --- | --- |
| `--long-trip-hours` | `12` | trips longer than this are flagged under "Needs a look" |
| `--maintenance-due-soon-km` | `500` | how far ahead of the service interval a vehicle counts as due soon |

`--long-trip-hours` must be more than 0 and `--maintenance-due-soon-km`
must be 0 or more; anything else is rejected before the report runs.

Exports often cover more than one day. `--date YYYY-MM-DD` keeps only
the trips that started on that calendar day, and `--since YYYY-MM-DD`
keeps trips that started on or after it; filtering is by start date, so
a trip that started the day before but ended after midnight belongs to
the day it started. With neither option, every row is used, as before.

Bad rows never crash the report. They are collected and printed at the
bottom under "Rows skipped while loading", because in practice one broken
export row should not block the whole morning summary.

Timestamps are taken as-is by default: a naive `started_at` keeps its
wall-clock time and an offset-aware one keeps its own offset, so
`--date`/`--since` use whatever calendar the export itself used.
`--tz TIMEZONE` (an IANA name such as `Asia/Riyadh` or `UTC`, on
`report` and `notify`) pins the interpretation instead: naive
timestamps are read as wall-clock time in that zone, and offset-aware
timestamps are converted into it, so date filtering uses that zone's
calendar day — a trip stamped `2026-11-30T22:30:00Z` belongs to
1 December in Riyadh. Trip durations are unaffected, because both
timestamps move together. An unknown timezone name is rejected before
the report runs. With `--compare`, the same `--tz` applies to the
previous period's export too.

### Trips from the ERP REST API instead of a CSV

`report` and `notify` also accept `--api-url URL` in place of the trips
CSV path (the two cannot be combined, and one of them is required). The
endpoint must return JSON: either a bare list of trip records or an
object with a `trips` list, using the same field names as the CSV
columns above. Numbers may be real JSON numbers and `ended_at` may be
`null` for open trips — `examples/trips-api.json` shows the shape with
fictional data. Records go through exactly the same validation as CSV
rows: duplicates, blank ids and unparseable rows are skipped and listed
as `record N: ...` under "Rows skipped while loading", and `--date`,
`--since`, `--tz`, the thresholds and `--strict` all behave as usual.
If the endpoint needs a bearer token, set `OPS_API_TOKEN` in the
environment (never on the command line). The fetch retries 5xx
responses and fails fast on 4xx, like the webhook client; an
unreachable endpoint, a 4xx, or a body that is not valid JSON in the
shape above means the command could not run at all, so it exits 2
instead of reporting a misleading "no trips" day. The maintenance
export stays a CSV either way, and `validate` remains CSV-only.

If the endpoint paginates, the fetch follows it to the last page and
merges every page's records before validation, so a page-size cap
cannot quietly turn the report into a first-page-only summary. Both
common conventions work: a `{"trips": [...], "next": URL}` envelope
(`next` is `null` on the last page and may be relative), and a
`{"trips": [...], "page": 1, "total_pages": N}` envelope, where the
next page is the same URL with its `page` query parameter advanced.
A page that changes shape, a `next` link that cycles back, or more
than 100 pages is an error and exits 2 — a partial period must never
read as a complete one. Single-page responses behave exactly as
before.

`--compare PREVIOUS.csv` adds a "Compared with previous period" section
with the change in trips, completed trips, distance, fuel and fuel use
(L/100 km), each with its percentage change. It is stateless: the previous
export is supplied on the command line and used exactly as given (the
current period's `--date`/`--since` filter does not apply to it), and
nothing is stored between runs. A percentage is omitted when the previous
value is 0. In JSON output the same numbers appear under `trend`, and
`notify` includes them in the webhook payload. The same previous export
also drives the per-vehicle "Fuel vs own history" check described above,
so no separate history file or database is needed for that either.

## Exit codes

Every command uses the same exit codes, so cron and n8n can react
without parsing the output:

| Code | Meaning |
| --- | --- |
| `0` | Success. Without `--strict`, skipped rows are listed in the report and do not change this. |
| `1` | `--strict` found bad input rows (on `notify`, the webhook is not called), or the webhook call itself failed. |
| `2` | The command could not run at all: bad arguments, an unreadable / malformed input file, or an unreachable / misbehaving `--api-url` endpoint. |

`--strict` is available on `validate`, `report` and `notify`. It never
changes the report itself — only the exit code (and, for `notify`,
whether the webhook is called) — so adding it to an existing cron job
is safe: clean mornings behave exactly as before, dirty ones now fail
loudly instead of posting a summary built from partial data.

## How I run it

Cron on a small VM, early morning, after the ERP export lands in a shared
folder:

```cron
30 5 * * 0-4  cd /opt/ops-automation-toolkit && .venv/bin/ops-auto notify \
  /data/exports/trips.csv --maintenance /data/exports/maintenance.csv \
  --webhook "$OPS_WEBHOOK_URL" >> /var/log/ops-auto.log 2>&1
```

(Sunday–Thursday, matching the working week here.) The webhook goes to an
n8n workflow that formats the headline and posts it to the ops group;
`examples/n8n-webhook-workflow.json` is a sanitised version of that flow.

There is also a Dockerfile if you would rather run it in a container:

```bash
docker build -t ops-auto .
docker run --rm -v "$PWD/examples:/data:ro" ops-auto \
  report /data/trips.csv --maintenance /data/maintenance.csv
```

## Development

```bash
python -m unittest discover -s tests -v
```

Tests cover the CSV edge cases I have actually hit (duplicates after a
re-export, blank ids, comma-formatted numbers, mixed date formats),
timezone conversion for `--tz`, the per-driver aggregation and sorting,
the maintenance forecast's pace maths (including the no-pace and
overdue cases), the HTML report (standalone document, all sections
present, free-text values escaped so an export cannot inject markup),
the per-vehicle fuel check against each vehicle's own previous rate
(the 25% margin, the 100 km guard in both periods, and the new-vehicle
and zero-previous-rate cases), the API input (JSON records parsed with the same validation as CSV
rows, the `fetch_json` retry / fail-fast contract, pagination
followed and merged for both the `next`-link and `page`/`total_pages`
envelope shapes — with cycle and page-limit guards — and `--api-url`
end to end with the fetch stubbed), plus the summary maths. One test also
checks that the version in `pyproject.toml`, `ops_automation.__version__`
and the newest CHANGELOG entry all agree, so a release bump cannot land
in only one place. CI runs them on Python 3.11 and 3.12.

## Limitations / things I want to add

- The API input is read-only: paginated endpoints are followed to the
  last page, but there is no incremental sync — each run still reads
  the whole period — and the maintenance export is still a CSV.
- Fuel outliers compare each vehicle with the same day's fleet median,
  and — with `--compare` — with its own rate in that one previous
  export. A baseline averaged over many stored periods would be
  steadier, but that needs stored history (see the next point).
- No database. Each run is stateless; the week-over-week trend and the
  own-history fuel check both work by passing the previous period's
  export with `--compare`, not by storing history.
- One timezone per run. `--tz` interprets the whole export in a single
  named zone; an export that mixes zones row by row is not handled.

## Licence

MIT — see [LICENSE](LICENSE).
