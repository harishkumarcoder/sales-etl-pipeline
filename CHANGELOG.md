# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-29

### Added
- Daily ETL flow (Prefect): extract sales CSVs, a customer master file and a REST API (products, FX
  rates); clean and enrich with pandas; load a PostgreSQL star schema.
- Data-quality gate with 22 checks; failing batches are quarantined and nothing is loaded.
- Rejected rows stored with a reason in `etl.rejected_rows`; run audit in `etl.pipeline_runs`.
- Warehouse SQL tests (`sql/tests/`), run after every load and via `python -m sales_etl validate`.
- Idempotent, transactional loads with post-load reconciliation; hash-based incremental file detection.
- Inferred dimension members for late-arriving customers.
- Daily schedule (`python -m sales_etl serve`), Prefect UI via docker-compose.
- Unit, integration and end-to-end tests; CI (lint, SQL lint, security, tests on Python 3.12 and 3.13,
  DWH smoke run, Docker build); CodeQL; Dependabot.
