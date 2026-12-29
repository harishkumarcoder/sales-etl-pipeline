# Architecture

## Overview

A daily batch ELT/ETL pipeline. Sources land as files and API responses; pandas does the cleaning;
a data-quality gate decides whether the batch may enter the warehouse; PostgreSQL stores a star schema;
Prefect schedules, retries and records every run.

```mermaid
flowchart LR
    subgraph Sources
        A[POS CSV drops<br/>data/incoming/sales_*.csv]
        B[Customer master<br/>data/reference/customers.csv]
        C[REST API<br/>/products · /exchange-rates]
    end
    A & B & C --> E[Extract<br/>sha256 file detection<br/>paginated API + retries]
    E --> T[Transform<br/>parse · standardise · dedupe<br/>FX to USD · derive amounts]
    T -->|bad rows + reason| R[(etl.rejected_rows)]
    T --> Q{Data-quality gate<br/>22 checks}
    Q -->|error| X[Quarantine files<br/>status failed_quality]
    Q -->|pass / warn| L[Load: one transaction<br/>staging → dims → fact<br/>→ reconcile]
    L --> W[(dw star schema)]
    L --> AR[Archive files]
    AR --> V{Warehouse SQL tests<br/>sql/tests/*.sql}
    V -->|fail| F[status failed_validation]
    V -->|pass| S[status success]
    Q -.-> D[(etl.dq_results)]
    V -.-> D
```

## Components

| Module | Responsibility | Does I/O? |
|---|---|---|
| `sales_etl/config.py` | Settings from environment / `.env`; refuses to run without `DATABASE_URL` | env only |
| `sales_etl/extract.py` | Read CSVs as text, validate headers, hash files; `SalesAPIClient` with timeout, retry/backoff, pagination, payload validation | files, HTTP |
| `sales_etl/transform.py` | Pure pandas: parse, standardise, reject with reasons, dedupe, FX conversion, derived amounts | no |
| `sales_etl/quality.py` | Reusable check library + the pre-load suite; `QualityReport` (pass/warn/error) | no |
| `sales_etl/load.py` | DDL, staging, upserts, inferred members, reconciliation, run audit | PostgreSQL |
| `sales_etl/validate.py` | Runs `sql/tests/*.sql` against the warehouse | PostgreSQL |
| `sales_etl/pipeline.py` | Prefect flow and tasks: ordering, concurrency, retries, artifacts | orchestrates |
| `sales_etl/__main__.py` | CLI: `init-db`, `run`, `serve`, `validate` | - |
| `mock_api/server.py` | Stand-in for the upstream API (stdlib), with failure injection | HTTP |
| `scripts/generate_data.py` | Deterministic messy sample data | files |

Keeping `transform` and `quality` free of I/O makes them fast to unit test. Only `load` writes to the warehouse.

## Flow, step by step

1. **Discover**: list `sales_*.csv`, hash each file, skip hashes already in `etl.processed_files`
   (unless `--force`). No new files means the run ends as `no_new_data`.
2. **Extract** (concurrently): sales CSVs, customer master, products (paginated) and FX rates. API tasks
   retry at two levels: HTTP (urllib3 backoff on 429/5xx) and Prefect task retries (5s, 15s, 30s).
3. **Transform**: see [data-quality.md](data-quality.md#cleaning-rules) for every rule.
4. **Data-quality gate**: 22 checks. Results go to `etl.dq_results` and a Prefect markdown artifact.
   Any `error` failure quarantines the files, marks the run `failed_quality` and loads nothing.
5. **Load**, in **one transaction**:
   staging tables → upsert `dim_customer`, `dim_product` (SCD1, update only when changed) → add
   `dim_date` rows → create *inferred* customers for unknown IDs → upsert `fact_sales` on
   `(order_id, line_no)` → **reconcile** row count and revenue for this run, rolling back on mismatch →
   record processed file hashes → drop staging.
6. **Archive** the files to `data/archive/<run>/`.
7. **Warehouse SQL tests**: 10 assertions over the loaded warehouse. A failure marks the run `failed_validation`.
8. **Audit**: `etl.pipeline_runs` gets the final status and row counts.

## Warehouse model

```mermaid
erDiagram
    dim_date ||--o{ fact_sales : date_key
    dim_customer ||--o{ fact_sales : customer_key
    dim_product ||--o{ fact_sales : product_key
    fact_sales {
        text order_id PK
        int line_no PK
        int date_key FK
        int customer_key FK
        int product_key FK
        int quantity
        numeric unit_price
        char currency
        numeric fx_rate_to_usd
        numeric discount_pct
        numeric gross_amount
        numeric discount_amount
        numeric net_amount
        numeric net_amount_usd
        text source_file
        uuid run_id
    }
    dim_customer {
        serial customer_key PK
        text customer_id UK
        text email
        text country
        text segment
        bool is_inferred
    }
    dim_product {
        serial product_key PK
        text product_id UK
        text product_name
        text category
        text brand
        numeric list_price_usd
        bool is_active
    }
    dim_date {
        int date_key PK
        date full_date
        smallint year
        smallint quarter
        smallint month
        bool is_weekend
    }
```

- **Grain** of `fact_sales`: one order line.
- **Schemas**: `dw` (star schema + views), `staging` (transient), `etl` (`pipeline_runs`,
  `processed_files`, `rejected_rows`, `dq_results`).
- **Views**: `dw.v_daily_sales`, `dw.v_sales_by_category`, `dw.v_sales_by_country`.
- DDL: [`sql/schema.sql`](../sql/schema.sql). It's idempotent and runs at the start of every flow.

## Reliability properties

| Property | How |
|---|---|
| Idempotent re-runs | Natural-key upserts; file hashes; `--force` reprocessing gives the same row counts |
| Atomic loads | Single transaction for dims + fact + file registration |
| No silent data loss | Rejects stored with reasons; reconciliation catches rows dropped by joins; inferred members |
| Bad data stays out | Pre-load gate with thresholds; quarantine |
| Warehouse integrity | Post-load SQL tests; FK and CHECK constraints in DDL |
| Observability | Run audit table, DQ results table, Prefect UI logs and artifacts |
| Transient failures | Two-level retries on network calls |

## Decisions

- **Prefect over Airflow**: runs natively on Windows and needs no separate scheduler or worker for one
  flow. The step logic is plain Python, so an Airflow DAG could call the same functions.
- **Read as text, type in transform**: unparseable values become explainable rejects, not read errors.
- **SCD type 1** for customers and products: reporting needs current attributes; history can be added
  as SCD2 later without changing the fact grain.
- **USD as the reporting currency**: FX rates come from the API at load time and are stored per row
  (`fx_rate_to_usd`), so historical facts don't change when rates move.
