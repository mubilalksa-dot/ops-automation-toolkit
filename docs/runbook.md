# Runbook

Notes for whoever is on call when the morning summary does not show up.

## Check in this order

1. **Did the export land?** Look for today's `trips.csv` in the exports
   folder and check its timestamp. Most "the automation is broken" mornings
   turn out to be an export that never ran.
2. **Validate it by hand:**

   ```bash
   ops-auto validate /data/exports/trips.csv
   ```

   A handful of skipped rows is normal. Hundreds usually means the export
   format changed — check the header row first.
3. **Dry-run the webhook:**

   ```bash
   ops-auto notify /data/exports/trips.csv \
     --webhook "$OPS_WEBHOOK_URL" --dry-run
   ```

   If the payload looks right, the problem is downstream (n8n down, token
   rotated, chat webhook changed).
4. **Logs:** `/var/log/ops-auto.log`. The client retries 5xx responses
   three times with backoff and fails fast on 4xx, so a 401/403 in the log
   means fix the token, do not just re-run.

## Common issues

- **Duplicate trip ids after a re-export.** Expected. They are skipped and
  listed in the report; no action needed unless the count jumps.
- **Fuel use suddenly drops.** Usually a fuel column exported blank.
  Check the "distance recorded, no fuel entry" flags before celebrating.
- **A vehicle is overdue but was serviced yesterday.** The maintenance
  export is only as fresh as the workshop's last update. Confirm with the
  workshop before escalating.

## Reading trips from the ERP API instead of the export

If the ERP API is available, the morning job can skip the CSV export:

```bash
ops-auto report --api-url https://erp.example.invalid/api/trips \
  --maintenance /data/exports/maintenance.csv
```

The endpoint returns the period's trips as JSON (a list, or a
`{"trips": [...]}` object) with the CSV column names; the report,
filters and `--strict` behave exactly as with a file, and bad records
are listed as `record N: ...`. Set the bearer token in `OPS_API_TOKEN`,
never in the command. If the run exits 2 with a `GET ... failed`
message, the API is the problem — 4xx means check the token/URL, 5xx
after retries means the gateway is down — do not fall back to
yesterday's CSV and present it as today's. A body that is not valid
JSON (for example an HTML login page from an expired session) also
exits 2 on purpose: an empty-looking fetch must never read as a day
with no trips. `validate` is CSV-only, so validate a saved copy of the
JSON response by eye against `examples/trips-api.json` if the shape is
in doubt.

If the endpoint caps its page size, that is handled: a
`{"trips": [...], "next": ...}` or `{"trips": [...], "page": ...,
"total_pages": ...}` envelope is followed to the last page and all
pages are merged before the report is built. An exit 2 mentioning
pagination means the pages disagreed with each other — a later page
without a `trips` list, a `next` link looping back, or more than 100
pages — and the run reported nothing rather than a first-page-only
summary that would look like a quiet day. Check the endpoint's page
size and envelope shape; do not work around it by reporting one page.

## The export covers several days

Do not hand-edit the CSV. Filter by start date instead:

```bash
# Just one day
ops-auto report /data/exports/trips.csv --date 2026-12-01

# That day onwards (for catching up after a missed morning)
ops-auto report /data/exports/trips.csv --since 2026-12-01
```

A trip belongs to the day it started, even if it ended after midnight.
`--date` and `--since` cannot be used together, and both also work on
`notify`.

## Exports stamped in another timezone

If the export's timestamps are in UTC (or any zone other than the ops
team's), pass `--tz` with the zone the report should be dated in:

```bash
ops-auto report /data/exports/trips.csv --tz Asia/Riyadh --date 2026-12-01
```

Naive timestamps are read as wall-clock time in that zone and
offset-aware ones are converted into it, so a late-evening UTC trip can
land on the next local day. Without `--tz`, timestamps are taken as-is
— the old behaviour — so check which stamp an export uses before
adding `--tz` to the cron command, and keep the same `--tz` on every
run for that export, or day boundaries will shift between reports.

## Comparing with the previous period

Keep last week's (or yesterday's) export instead of overwriting it, then:

```bash
ops-auto report /data/exports/trips.csv \
  --compare /data/exports/trips-previous.csv
```

The report gains a "Compared with previous period" section: trips,
distance and fuel deltas with percentages. Nothing is stored — the
previous file is the whole comparison — so name the files clearly by
period. A missing percentage means the previous value was 0.

The same comparison also produces a "Fuel vs own history" section
when a vehicle is burning more than 25% more fuel than *it* did in
the previous export (at least 100 km of completed trips in both
periods). Treat that flag differently from a fleet-median outlier:
the vehicle changed, not just the fleet around it, so check it for a
leak, a dragging brake or a fuel-recording change first. No section
means no vehicle crossed the margin — a vehicle missing from the
previous export, or with no fuel recorded then, is silently skipped
rather than compared against an invented baseline.

## Emailing the report as HTML

For people who will not read Markdown in a chat window, render the
same summary as a single HTML file and attach it to the morning email:

```bash
ops-auto report /data/exports/trips.csv \
  --maintenance /data/exports/maintenance.csv \
  --format html --out /tmp/ops-report.html
```

The file is self-contained (inline CSS, no scripts, nothing fetched
from the network), so it opens the same offline and in a mail client
preview. It carries exactly the sections the Markdown report has —
headline, trend when `--compare` is used, drivers, fuel outliers,
maintenance watch, flags and skipped rows — and `--strict`, `--date`,
`--tz` and the thresholds behave as usual. Values from the export are
escaped, so a stray `<` in a driver name cannot break the page.

## Reading the "By driver" section

The driver table is sorted by completed distance, heaviest first.
Distance and fuel count completed trips only, so a driver whose trips
are mostly open or cancelled can sit low in the table while still
showing a high trip count — check the status counts in brackets before
comparing drivers. A "(no driver recorded)" row means the export left
the driver column blank; fix that in the ERP export, not by hand-editing
the CSV, or the next run will split the same driver's work again.

## Reading the maintenance forecast

Each vehicle on the maintenance watch may carry a line like
"~0.8 days until due at recent pace 428.0 km/day". The pace is the
vehicle's completed distance in the trips export divided by the days
it actually ran in that export, so a one-day export gives that day's
pace — treat the estimate as a rough booking signal, not a promise,
and prefer a multi-day export when you need a steadier average. No
forecast line means the vehicle had no completed trips in the export;
check the export covers that vehicle before assuming it is idle. An
overdue vehicle reads "due now" with its pace, for context.

## Tuning the thresholds

Two thresholds are CLI options on `report` and `notify`, with the
historical values as defaults:

- `--long-trip-hours` (default 12) — trips longer than this are flagged.
  Lower it for a fleet that mostly runs short city routes.
- `--maintenance-due-soon-km` (default 500) — how far ahead of the
  service interval a vehicle counts as due soon. Raise it if the
  workshop needs more lead time to book a vehicle in.

Change them in the cron command, not in the code, so the setting is
visible where the job runs.

## Alerting on failure

The morning job should fail loudly, not silently post a partial summary.
All commands share one exit-code contract:

- `0` — success (without `--strict`, skipped rows do not change this)
- `1` — `--strict` found bad input rows (on `notify` the webhook is not
  called), or the webhook call failed
- `2` — the command could not run: bad arguments, unreadable or
  malformed input file

Run the cron job with `--strict` and let the scheduler alert on a
non-zero exit:

```cron
30 5 * * 0-4  cd /opt/ops-automation-toolkit && .venv/bin/ops-auto notify \
  /data/exports/trips.csv --maintenance /data/exports/maintenance.csv \
  --webhook "$OPS_WEBHOOK_URL" --strict >> /var/log/ops-auto.log 2>&1 || \
  mail -s "ops-auto FAILED on $(hostname)" ops-oncall@example.invalid < /var/log/ops-auto.log
```

In n8n, put an IF node (or the workflow's error trigger) on the Execute
Command node's exit code: `0` continues as normal, `1` means "export had
bad rows or the webhook failed — check the skipped-rows list and the
export itself", `2` means "the job never ran properly — check the file
path, the export's header row and the command's arguments first". Do not
auto-retry on `1`: re-running will not fix bad rows. A retry only helps
for a transient webhook 5xx, which the client already retries itself.

## Changing the schedule

The cron entry lives on the VM, not in this repo. Keep the Sunday–Thursday
pattern unless the ops team's week changes, and avoid running it before
the ERP export finishes (currently 05:30, export lands around 05:10).
