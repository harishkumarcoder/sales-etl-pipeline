# Runbook

Operating the pipeline day to day: what each run status means and what to do about it.

## Where to look

| What | Where |
|---|---|
| Run history, logs, DQ report artifact | Prefect UI → http://localhost:4200 → Runs |
| Run audit | `SELECT * FROM etl.pipeline_runs ORDER BY started_at DESC;` |
| Failed checks | `SELECT * FROM etl.dq_results WHERE NOT passed ORDER BY checked_at DESC;` |
| Rejected rows | `SELECT reason, COUNT(*) FROM etl.rejected_rows GROUP BY 1;` |
| Warehouse health | `python -m sales_etl validate` |

## Run statuses

| Status | Meaning | Action |
|---|---|---|
| `success` | Loaded, archived, warehouse tests passed | none |
| `no_new_data` | No new file (or same content as before) | check the upstream file drop if a file was expected |
| `failed_quality` | Pre-load gate failed; files in `data/quarantine/<run>/`; **nothing loaded** | see below |
| `failed_validation` | Loaded, but a warehouse SQL test failed | see below |
| `failed` | Unexpected error (API down, DB down, bad file header) | read `etl.pipeline_runs.error` and the Prefect logs |

### `failed_quality`

1. Find the failing checks for the run:
   `SELECT check_name, detail FROM etl.dq_results WHERE run_id = '<run>' AND NOT passed;`
2. A high `reject_ratio`: look at `etl.rejected_rows` for that run to see which reason dominates.
3. Get a corrected file from the source, put it in `data/incoming/`, and run `python -m sales_etl run`.
   If the data is actually fine and the threshold is too strict, raise `MAX_REJECT_RATIO` deliberately,
   then move the quarantined file back to `data/incoming/`.

### `failed_validation`

`python -m sales_etl validate` prints the failing rule with sample rows. The load already committed, so
fix the root cause (code or source), then reprocess with `python -m sales_etl run --force` after
copying the files back from `data/archive/<run>/`. Re-runs are idempotent.

## Common operations

| Task | Command |
|---|---|
| Run now | `python -m sales_etl run` or Prefect UI → Deployments → `daily-sales-etl` → Run |
| Backfill or reprocess | copy files into `data/incoming/` → `python -m sales_etl run --force` |
| Pause the schedule | Prefect UI → Deployments → `daily-sales-etl` → toggle schedule off |
| Change the schedule | set `SCHEDULE_CRON` / `SCHEDULE_TIMEZONE`, restart `serve` |
| Alert on failure | Prefect UI → Automations → trigger: flow run of `sales-etl` enters *Failed* → notify |
| Check the API | `curl http://localhost:8000/health` |
| Database shell | `docker exec -it sales_dw_postgres psql -U "$POSTGRES_USER" -d sales_dw` |

## Scheduling note

Scheduled runs need **both** the Prefect server (`docker compose up -d`) and the `serve` process
(`python -m sales_etl serve`, or the Docker image's default command) to be running. If `serve` stops,
runs pile up as *Late* in the UI. Restart `serve` and they are picked up.
