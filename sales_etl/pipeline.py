"""Prefect orchestration: the daily sales ETL flow.

extract (CSV files + REST API, in parallel)
    -> transform (clean / standardise / enrich)
    -> data-quality gate  ── fail ──> quarantine files, record results, fail the run
    -> load (one transaction: dims, facts, reconciliation)
    -> archive files
    -> warehouse SQL tests (sql/tests/*.sql) ── fail ──> run marked failed_validation
    -> record the run
"""

from __future__ import annotations

import shutil
import uuid
from datetime import date
from pathlib import Path

import pandas as pd
from prefect import flow, get_run_logger, task
from prefect.artifacts import create_markdown_artifact
from prefect.cache_policies import NO_CACHE

from . import extract, load, quality, transform, validate
from .config import Settings, get_settings


# --------------------------------------------------------------------- tasks
@task(name="discover-new-files", cache_policy=NO_CACHE)
def discover_new_files(settings: Settings, engine, force: bool = False) -> list[dict]:
    logger = get_run_logger()
    seen = set() if force else load.processed_file_hashes(engine)
    files = []
    for path in extract.list_sales_files(settings.incoming_dir):
        digest = extract.file_sha256(path)
        if digest in seen:
            logger.info("skipping %s: already loaded (same content hash)", path.name)
            continue
        files.append({"path": path, "file_name": path.name, "file_hash": digest})
    logger.info("%s new sales file(s) to process", len(files))
    return files


@task(name="extract-sales-csv", cache_policy=NO_CACHE)
def extract_sales(files: list[dict]) -> pd.DataFrame:
    frames = []
    for f in files:
        df = extract.read_sales_csv(f["path"])
        f["row_count"] = len(df)
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


@task(name="extract-customers-csv", cache_policy=NO_CACHE)
def extract_customers(settings: Settings) -> pd.DataFrame:
    return extract.read_customers_csv(settings.customers_file)


# Network calls get Prefect-level retries on top of the HTTP client's own retries.
@task(name="extract-products-api", retries=3, retry_delay_seconds=[5, 15, 30], cache_policy=NO_CACHE)
def extract_products(settings: Settings) -> pd.DataFrame:
    client = extract.SalesAPIClient(settings.api_base_url, settings.api_key, settings.api_timeout)
    return client.fetch_products()


@task(name="extract-fx-rates-api", retries=3, retry_delay_seconds=[5, 15, 30], cache_policy=NO_CACHE)
def extract_fx_rates(settings: Settings) -> dict[str, float]:
    client = extract.SalesAPIClient(settings.api_base_url, settings.api_key, settings.api_timeout)
    return client.fetch_fx_rates(settings.base_currency)


@task(name="transform", cache_policy=NO_CACHE)
def transform_all(sales_raw, customers_raw, products_raw, fx_rates):
    logger = get_run_logger()
    products = transform.clean_products(products_raw)
    customers = transform.clean_customers(customers_raw)
    result = transform.clean_sales(sales_raw, set(products["product_id"]), fx_rates)
    logger.info("transform stats: %s", result.stats)
    return customers, products, result


@task(name="data-quality-checks", cache_policy=NO_CACHE)
def run_quality(settings: Settings, customers, products, result, fx_rates) -> quality.QualityReport:
    logger = get_run_logger()
    report = quality.run_quality_checks(
        result.clean,
        customers,
        products,
        len(result.rejected),
        fx_rates.keys(),
        max_reject_ratio=settings.max_reject_ratio,
        freshness_max_age_days=settings.freshness_max_age_days,
        as_of=date.today(),
    )
    logger.info("data quality: %s", report.summary())
    for r in report.warnings:
        logger.warning("DQ warning %s.%s: %s", r.table_name, r.check_name, r.detail)
    for r in report.errors:
        logger.error("DQ error %s.%s: %s", r.table_name, r.check_name, r.detail)
    return report


@task(name="load-warehouse", cache_policy=NO_CACHE)
def load_warehouse(engine, run_id, customers, products, sales, files) -> dict:
    file_rows = [{k: f[k] for k in ("file_hash", "file_name", "row_count")} for f in files]
    return load.load_to_warehouse(engine, run_id, customers, products, sales, file_rows)


@task(name="warehouse-sql-tests", cache_policy=NO_CACHE)
def warehouse_sql_tests(engine, run_id: str) -> list[validate.SqlTestResult]:
    logger = get_run_logger()
    results = validate.run_sql_tests(engine)
    load.save_quality_results(
        engine,
        run_id,
        quality.QualityReport(
            [
                quality.CheckResult(
                    f"sql:{r.name}", "warehouse", quality.ERROR, r.passed, r.failing_rows, r.description
                )
                for r in results
            ]
        ),
    )
    logger.info("warehouse SQL tests:\n%s", validate.format_results(results))
    failed = [r for r in results if not r.passed]
    if failed:
        raise validate.WarehouseValidationError(failed)
    return results


@task(name="move-files", cache_policy=NO_CACHE)
def move_files(files: list[dict], target_dir: Path, run_id: str) -> None:
    dest = target_dir / run_id[:8]
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.move(str(f["path"]), dest / f["file_name"])
    get_run_logger().info("moved %s file(s) to %s", len(files), dest)


# ---------------------------------------------------------------------- flow
@flow(name="sales-etl", log_prints=True)
def sales_etl_flow(force: bool = False) -> dict:
    """Daily sales ETL. `force=True` reprocesses files even if their content was loaded before."""
    logger = get_run_logger()
    settings = get_settings()
    engine = load.get_engine(settings.database_url)
    load.init_schema(engine)

    run_id = str(uuid.uuid4())
    load.start_run(engine, run_id)
    logger.info("run %s started", run_id)
    stats = {"files_processed": 0, "rows_extracted": 0, "rows_rejected": 0, "rows_loaded": 0}
    try:
        files = discover_new_files(settings, engine, force)
        if not files:
            load.finish_run(engine, run_id, "no_new_data")
            return {"run_id": run_id, "status": "no_new_data", **stats}

        # Independent extracts run concurrently.
        products_f = extract_products.submit(settings)
        fx_f = extract_fx_rates.submit(settings)
        customers_f = extract_customers.submit(settings)
        sales_raw = extract_sales(files)
        products_raw, fx_rates, customers_raw = products_f.result(), fx_f.result(), customers_f.result()

        customers, products, result = transform_all(sales_raw, customers_raw, products_raw, fx_rates)
        stats.update(
            files_processed=len(files), rows_extracted=result.stats["rows_in"], rows_rejected=len(result.rejected)
        )

        report = run_quality(settings, customers, products, result, fx_rates)
        load.save_quality_results(engine, run_id, report)
        load.save_rejected_rows(engine, run_id, result.rejected)
        create_markdown_artifact(
            key="sales-etl-dq-report",
            markdown=f"# Sales ETL data quality\n\nRun `{run_id}`: {report.summary()}\n\n"
            f"Transform stats: `{result.stats}`\n\n{report.to_markdown()}",
            description="Data-quality results for the latest sales ETL run",
        )

        if not report.passed:
            move_files(files, settings.quarantine_dir, run_id)
            raise quality.DataQualityError(report)

        load_stats = load_warehouse(engine, run_id, customers, products, result.clean, files)
        stats["rows_loaded"] = load_stats["sales_loaded"]
        move_files(files, settings.archive_dir, run_id)
        warehouse_sql_tests(engine, run_id)
        load.finish_run(engine, run_id, "success", **stats)
        logger.info("run %s succeeded: %s", run_id, {**stats, **load_stats})
        return {"run_id": run_id, "status": "success", **stats, **load_stats}

    except quality.DataQualityError as exc:
        load.finish_run(engine, run_id, "failed_quality", error=str(exc), **stats)
        raise
    except validate.WarehouseValidationError as exc:
        load.finish_run(engine, run_id, "failed_validation", error=str(exc), **stats)
        raise
    except Exception as exc:
        load.finish_run(engine, run_id, "failed", error=f"{type(exc).__name__}: {exc}", **stats)
        raise
    finally:
        engine.dispose()
