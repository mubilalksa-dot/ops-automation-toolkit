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

## Changing the schedule

The cron entry lives on the VM, not in this repo. Keep the Sunday–Thursday
pattern unless the ops team's week changes, and avoid running it before
the ERP export finishes (currently 05:30, export lands around 05:10).
