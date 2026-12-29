"""Load: write the cleaned data into the PostgreSQL star schema.

Each batch is staged into the `staging` schema, then merged into `dw` with
INSERT ... ON CONFLICT (upsert), all in one transaction: a failed load leaves the
warehouse untouched, and re-running the same batch does not duplicate rows.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd
from sqlalchemy import Connection, Engine, create_engine, text

from .quality import QualityReport

log = logging.getLogger(__name__)
SCHEMA_SQL = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"


class LoadReconciliationError(RuntimeError):
    """What reached the warehouse does not match what was staged."""


def get_engine(database_url: str) -> Engine:
    return create_engine(database_url, pool_pre_ping=True)


def init_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(SCHEMA_SQL.read_text(encoding="utf-8"))


# ------------------------------------------------------------ run audit
def start_run(engine: Engine, run_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO etl.pipeline_runs (run_id, status) VALUES (CAST(:r AS uuid), 'running')"), {"r": run_id}
        )


def finish_run(
    engine: Engine,
    run_id: str,
    status: str,
    *,
    files_processed: int = 0,
    rows_extracted: int = 0,
    rows_rejected: int = 0,
    rows_loaded: int = 0,
    error: str | None = None,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("""
            UPDATE etl.pipeline_runs
               SET finished_at = now(), status = :status, files_processed = :fp, rows_extracted = :re,
                   rows_rejected = :rr, rows_loaded = :rl, error = :error
             WHERE run_id = CAST(:r AS uuid)"""),
            {
                "r": run_id,
                "status": status,
                "fp": files_processed,
                "re": rows_extracted,
                "rr": rows_rejected,
                "rl": rows_loaded,
                "error": (error or None) and error[:4000],
            },
        )


def processed_file_hashes(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(text("SELECT file_hash FROM etl.processed_files"))}


def save_quality_results(engine: Engine, run_id: str, report: QualityReport) -> None:
    rows = [
        {
            "r": run_id,
            "check_name": r.check_name,
            "table_name": r.table_name,
            "severity": r.severity,
            "passed": r.passed,
            "failed_rows": r.failed_rows,
            "detail": r.detail,
        }
        for r in report.results
    ]
    if not rows:
        return
    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO etl.dq_results (run_id, check_name, table_name, severity, passed, failed_rows, detail)
            VALUES (CAST(:r AS uuid), :check_name, :table_name, :severity, :passed, :failed_rows, :detail)"""),
            rows,
        )


def save_rejected_rows(engine: Engine, run_id: str, rejected: pd.DataFrame) -> None:
    if rejected.empty:
        return
    payload_cols = [c for c in rejected.columns if c not in ("reason",)]
    rows = [
        {
            "r": run_id,
            "source_file": rec.get("source_file"),
            "reason": rec["reason"],
            "raw": json.dumps({k: rec[k] for k in payload_cols}, default=str),
        }
        for rec in rejected.to_dict(orient="records")
    ]
    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO etl.rejected_rows (run_id, source_file, reason, raw_record)
            VALUES (CAST(:r AS uuid), :source_file, :reason, CAST(:raw AS jsonb))"""),
            rows,
        )


# ------------------------------------------------------------ warehouse load
def _stage(conn: Connection, df: pd.DataFrame, table: str) -> None:
    df.to_sql(table, conn, schema="staging", if_exists="replace", index=False, method="multi", chunksize=1000)


def upsert_customers(conn: Connection, customers: pd.DataFrame) -> int:
    _stage(conn, customers, "customers")
    result = conn.execute(
        text("""
        INSERT INTO dw.dim_customer AS d
               (customer_id, first_name, last_name, email, country, segment, signup_date, is_inferred, updated_at)
        SELECT customer_id, first_name, last_name, email, country, segment, CAST(signup_date AS date), FALSE, now()
          FROM staging.customers
        ON CONFLICT (customer_id) DO UPDATE
           SET first_name = EXCLUDED.first_name, last_name = EXCLUDED.last_name, email = EXCLUDED.email,
               country = EXCLUDED.country, segment = EXCLUDED.segment, signup_date = EXCLUDED.signup_date,
               is_inferred = FALSE, updated_at = now()
         WHERE d.is_inferred
            OR (d.first_name, d.last_name, d.email, d.country, d.segment, d.signup_date)
               IS DISTINCT FROM
               (EXCLUDED.first_name, EXCLUDED.last_name, EXCLUDED.email, EXCLUDED.country,
                EXCLUDED.segment, EXCLUDED.signup_date)""")
    )
    return result.rowcount


def upsert_products(conn: Connection, products: pd.DataFrame) -> int:
    _stage(conn, products, "products")
    result = conn.execute(
        text("""
        INSERT INTO dw.dim_product AS d
               (product_id, product_name, category, brand, list_price_usd, is_active, updated_at)
        SELECT product_id, product_name, category, brand, list_price_usd, is_active, now()
          FROM staging.products
        ON CONFLICT (product_id) DO UPDATE
           SET product_name = EXCLUDED.product_name, category = EXCLUDED.category, brand = EXCLUDED.brand,
               list_price_usd = EXCLUDED.list_price_usd, is_active = EXCLUDED.is_active, updated_at = now()
         WHERE (d.product_name, d.category, d.brand, d.list_price_usd, d.is_active)
               IS DISTINCT FROM
               (EXCLUDED.product_name, EXCLUDED.category, EXCLUDED.brand, EXCLUDED.list_price_usd,
                EXCLUDED.is_active)""")
    )
    return result.rowcount


def load_sales(conn: Connection, sales: pd.DataFrame, run_id: str) -> int:
    _stage(conn, sales, "sales")

    conn.execute(
        text("""
        INSERT INTO dw.dim_date (date_key, full_date, year, quarter, month, month_name, day,
                                 day_of_week, day_name, is_weekend)
        SELECT CAST(to_char(d, 'YYYYMMDD') AS integer), d,
               EXTRACT(YEAR FROM d), EXTRACT(QUARTER FROM d), EXTRACT(MONTH FROM d), trim(to_char(d, 'Month')),
               EXTRACT(DAY FROM d), EXTRACT(ISODOW FROM d), trim(to_char(d, 'Day')), EXTRACT(ISODOW FROM d) IN (6, 7)
          FROM (SELECT DISTINCT CAST(order_date AS date) AS d FROM staging.sales) dates
        ON CONFLICT (date_key) DO NOTHING""")
    )

    # Late-arriving customers (and GUEST): create inferred members so no sale is lost.
    inferred = conn.execute(
        text("""
        INSERT INTO dw.dim_customer (customer_id, is_inferred)
        SELECT DISTINCT customer_id, TRUE FROM staging.sales
        ON CONFLICT (customer_id) DO NOTHING""")
    ).rowcount
    if inferred:
        log.info("created %s inferred customer member(s)", inferred)

    loaded = conn.execute(
        text("""
        INSERT INTO dw.fact_sales (order_id, line_no, date_key, customer_key, product_key, store_id, payment_method,
                                   quantity, unit_price, currency, fx_rate_to_usd, discount_pct, gross_amount,
                                   discount_amount, net_amount, net_amount_usd, source_file, run_id, loaded_at)
        SELECT s.order_id, s.line_no, s.date_key, c.customer_key, p.product_key, s.store_id, s.payment_method,
               s.quantity, s.unit_price, s.currency, s.fx_rate_to_usd, s.discount_pct, s.gross_amount,
               s.discount_amount, s.net_amount, s.net_amount_usd, s.source_file, CAST(:run_id AS uuid), now()
          FROM staging.sales s
          JOIN dw.dim_customer c ON c.customer_id = s.customer_id
          JOIN dw.dim_product  p ON p.product_id  = s.product_id
        ON CONFLICT (order_id, line_no) DO UPDATE
           SET date_key = EXCLUDED.date_key, customer_key = EXCLUDED.customer_key,
               product_key = EXCLUDED.product_key, store_id = EXCLUDED.store_id,
               payment_method = EXCLUDED.payment_method, quantity = EXCLUDED.quantity,
               unit_price = EXCLUDED.unit_price, currency = EXCLUDED.currency,
               fx_rate_to_usd = EXCLUDED.fx_rate_to_usd, discount_pct = EXCLUDED.discount_pct,
               gross_amount = EXCLUDED.gross_amount, discount_amount = EXCLUDED.discount_amount,
               net_amount = EXCLUDED.net_amount, net_amount_usd = EXCLUDED.net_amount_usd,
               source_file = EXCLUDED.source_file, run_id = EXCLUDED.run_id, loaded_at = now()"""),
        {"run_id": run_id},
    ).rowcount

    # Post-load reconciliation: row count and revenue in the warehouse must match the batch.
    db_rows, db_revenue = conn.execute(
        text("""
        SELECT COUNT(*), COALESCE(SUM(net_amount_usd), 0) FROM dw.fact_sales WHERE run_id = CAST(:r AS uuid)"""),
        {"r": run_id},
    ).one()
    expected_revenue = round(float(sales["net_amount_usd"].sum()), 2)
    if db_rows != len(sales) or abs(float(db_revenue) - expected_revenue) > 0.01:
        raise LoadReconciliationError(
            f"staged {len(sales)} rows / {expected_revenue} USD but warehouse has {db_rows} rows / {db_revenue} USD"
        )
    return loaded


def record_processed_files(conn: Connection, run_id: str, files: list[dict]) -> None:
    if files:
        conn.execute(
            text("""
            INSERT INTO etl.processed_files (file_hash, file_name, row_count, run_id)
            VALUES (:file_hash, :file_name, :row_count, CAST(:r AS uuid))
            ON CONFLICT (file_hash) DO UPDATE SET run_id = EXCLUDED.run_id, processed_at = now()"""),
            [{**f, "r": run_id} for f in files],
        )


def load_to_warehouse(
    engine: Engine, run_id: str, customers: pd.DataFrame, products: pd.DataFrame, sales: pd.DataFrame, files: list[dict]
) -> dict:
    """Load dimensions, then facts, then mark files processed: one transaction, all or nothing."""
    with engine.begin() as conn:
        customers_changed = upsert_customers(conn, customers)
        products_changed = upsert_products(conn, products)
        sales_loaded = load_sales(conn, sales, run_id)
        record_processed_files(conn, run_id, files)
        for table in ("sales", "customers", "products"):
            conn.execute(text(f"DROP TABLE IF EXISTS staging.{table}"))
    stats = {
        "customers_upserted": customers_changed,
        "products_upserted": products_changed,
        "sales_loaded": sales_loaded,
    }
    log.info("load complete: %s", stats)
    return stats
