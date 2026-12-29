# Sales ETL Pipeline

[![CI](https://github.com/harishkumarcoder/sales-etl-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/harishkumarcoder/sales-etl-pipeline/actions/workflows/ci.yml)
[![CodeQL](https://github.com/harishkumarcoder/sales-etl-pipeline/actions/workflows/codeql.yml/badge.svg)](https://github.com/harishkumarcoder/sales-etl-pipeline/actions/workflows/codeql.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Coverage](https://img.shields.io/badge/coverage-%E2%89%A590%25-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**What it does:** every day it pulls sales data from **CSV files** and a **REST API**, cleans it with
**pandas**, checks it with a **data-quality gate**, and loads it into a **PostgreSQL star schema**.
**Prefect** orchestrates and schedules the runs.

**Stack:** Python 3.11+ · pandas · Prefect 3 · PostgreSQL 16 · SQLAlchemy · Docker · pytest · GitHub Actions

```
CSV drops + customer file + REST API ──► extract ──► transform ──► 22 DQ checks ──► load (1 transaction)
                                                       │                │                  │
                                              rejected rows      fail: quarantine   warehouse SQL tests
                                              (with reason)      nothing loaded     → dw star schema
```

## Features

- **Extract**: CSVs read as text with header validation; SHA-256 per file, so the same file is never
  loaded twice. The REST client has timeouts, pagination and exponential-backoff retries, plus Prefect
  task retries on top.
- **Transform**: fixes mixed date formats, `$1,234.50` prices, padded or lowercase currencies, `15`
  meaning 15%, duplicates, country spellings and emails; converts to USD and derives amounts.
  Unfixable rows are **rejected with a reason**, never dropped silently.
- **Data quality**: 22 pre-load checks (nulls, uniqueness, ranges, accepted values, referential
  integrity, reconciliation, freshness, reject ratio). A failing batch is **quarantined** and nothing is
  loaded. Ten **warehouse SQL tests** run after every load.
- **Load**: star schema (`fact_sales` + date, customer and product dimensions), **one transaction**,
  **idempotent** upserts, **post-load reconciliation**, inferred members for late-arriving customers.
- **Scheduling**: daily cron (02:00 by default), Prefect UI, every run audited in `etl.pipeline_runs`.

## Quick start

Prerequisites: Python 3.11+, Docker with Compose, git.

```bash
# 1. Install (creates .venv, pinned deps, git hooks, .env)
make setup                      # Windows PowerShell: .\scripts\dev.ps1 setup
#    then edit .env: set POSTGRES_PASSWORD and the same password in DATABASE_URL / TEST_DATABASE_URL

# 2. Start PostgreSQL (:5433), the source API (:8000) and the Prefect server + UI (:4200)
make up

# 3. Generate 7 days of messy sample data
make data

# 4. Run the pipeline once, then check the warehouse
make run
make validate

# 5. Run on the daily schedule (UI: http://localhost:4200)
make serve
```

<details>
<summary>Without make (plain commands)</summary>

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt        # Windows: .venv\Scripts\pip ...
cp .env.example .env                                 # Windows: copy .env.example .env
docker compose up -d
.venv/bin/python scripts/generate_data.py --days 7
.venv/bin/python -m sales_etl run
.venv/bin/python -m sales_etl validate
.venv/bin/python -m sales_etl serve                  # or: serve --cron "*/5 * * * *"
```
</details>

## Usage

```text
python -m sales_etl init-db     create schemas, tables and views (idempotent)
python -m sales_etl run         run the pipeline once (--force reprocesses already-loaded files)
python -m sales_etl serve       run on SCHEDULE_CRON in SCHEDULE_TIMEZONE
python -m sales_etl validate    run the warehouse SQL tests; exit code 1 on failure
```

### Example: a run

```text
$ python -m sales_etl run
INFO  7 new sales file(s) to process
INFO  fetched 120 products over 2 page(s)
INFO  transform stats: {'rows_in': 4514, 'blank_rows': 21, 'rejected': 165, 'duplicates_removed': 81,
      'rows_out': 4247, 'reject_reasons': {'invalid_quantity': 100, 'unknown_product': 44,
      'unknown_currency': 11, 'invalid_order_date': 10}}
INFO  data quality: 22 checks: 20 passed, 2 warnings, 0 errors
INFO  created 25 inferred customer member(s)
INFO  warehouse SQL tests: 10/10 warehouse SQL tests passed
{'status': 'success', 'files_processed': 7, 'rows_extracted': 4514, 'rows_rejected': 165, 'rows_loaded': 4247}
```

### Example: a bad batch is stopped

```text
ERROR DQ error sales.reject_ratio: 36.74% rejected (max 10%)
sales_etl.quality.DataQualityError: data-quality checks failed: sales.reject_ratio
→ file moved to data/quarantine/<run>/, nothing loaded, run status = failed_quality
```

### Example: query the warehouse

```sql
SELECT * FROM dw.v_daily_sales ORDER BY full_date;
--  full_date  | orders | units | revenue_usd | avg_order_value_usd
-- 2026-12-17  |    247 |  1230 |   106742.17 |              432.15

SELECT category, SUM(revenue_usd) FROM dw.v_sales_by_category GROUP BY 1 ORDER BY 2 DESC;
SELECT status, rows_loaded, rows_rejected FROM etl.pipeline_runs ORDER BY started_at DESC;
```

## Testing

| Level | What | Command |
|---|---|---|
| Unit | cleaning rules, DQ checks, API client, CLI | `make test-unit` (no database) |
| Integration | loads, idempotency, rollback, SQL tests against PostgreSQL | `make test-integration` |
| End-to-end | the real Prefect flow + HTTP API + PostgreSQL: success, incremental, quarantine | `make test-e2e` |
| Warehouse SQL | `sql/tests/*.sql` on live data | `make validate` |
| All + coverage | fails under 90% (currently 96%) | `make coverage` |

Integration and e2e tests use `TEST_DATABASE_URL` (the `sales_dw_test` database created by docker-compose)
and are skipped if it isn't set.

## CI/CD

Every push and pull request runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml):

| Job | Runs |
|---|---|
| Lint | ruff lint + format, sqlfluff (Postgres), pre-commit hooks |
| Security | gitleaks (full history), bandit, pip-audit |
| Tests | unit → integration → e2e → coverage ≥ 90%, on Python 3.12 and 3.13, with a PostgreSQL service |
| DWH smoke | create schema twice, real pipeline run, warehouse SQL tests, re-run is a no-op |
| Docker | build the image and run it; validate docker-compose |

Plus [CodeQL](.github/workflows/codeql.yml) (weekly and on every push) and [Dependabot](.github/dependabot.yml)
for pip, GitHub Actions, Docker and docker-compose. Actions are pinned to commit SHAs.

## Configuration

All settings come from environment variables (`.env` locally). See [.env.example](.env.example).

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | warehouse connection (**required**, no default) |
| `TEST_DATABASE_URL` | database for integration and e2e tests |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | used by docker-compose |
| `API_BASE_URL`, `API_KEY`, `API_TIMEOUT_SECONDS` | source REST API |
| `INCOMING_DIR`, `ARCHIVE_DIR`, `QUARANTINE_DIR`, `CUSTOMERS_FILE` | file locations |
| `MAX_REJECT_RATIO`, `FRESHNESS_MAX_AGE_DAYS` | data-quality thresholds |
| `SCHEDULE_CRON`, `SCHEDULE_TIMEZONE` | schedule for `serve` |
| `PREFECT_API_URL` | Prefect server (needed for scheduling) |

## Project structure

```
sales_etl/                 the pipeline package
  config.py                settings from environment
  extract.py               CSV readers, file hashing, REST API client
  transform.py             cleaning, standardising, rejects, FX, derived amounts (pure pandas)
  quality.py               data-quality check library + pre-load suite
  load.py                  schema, staging, upserts, reconciliation, run audit
  validate.py              warehouse SQL test runner
  pipeline.py              Prefect flow and tasks
  __main__.py              CLI
sql/schema.sql             warehouse DDL + views (idempotent)
sql/tests/                 warehouse SQL data tests (zero rows = pass)
tests/                     unit, integration and e2e tests
mock_api/server.py         stand-in for the upstream REST API
scripts/generate_data.py   synthetic messy sample data
scripts/dev.ps1            Windows task runner (same tasks as the Makefile)
docs/                      architecture, data quality, runbook
.github/                   CI, CodeQL, Dependabot, templates
Dockerfile, docker-compose.yml, Makefile, pyproject.toml, requirements*.txt (lockfiles)
```

## Documentation

- [docs/architecture.md](docs/architecture.md): components, flow, warehouse model, design decisions
- [docs/data-quality.md](docs/data-quality.md): every cleaning rule, check and SQL test
- [docs/runbook.md](docs/runbook.md): run statuses, troubleshooting, operations

## Contributing, security, license

- [CONTRIBUTING.md](CONTRIBUTING.md): local setup, workflow, standards
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- [SECURITY.md](SECURITY.md): report vulnerabilities privately; how secrets are handled
- [CHANGELOG.md](CHANGELOG.md)
- Licensed under the [MIT License](LICENSE). All data in this repository is synthetic.
