"""End-to-end tests: the real Prefect flow, a real HTTP API, real files and a real PostgreSQL.

Needs TEST_DATABASE_URL (skipped otherwise). The mock API runs in a background thread on a
free port, and every file lives in a temporary directory.
"""

import json
import os
import random
import threading
from datetime import date, timedelta
from http.server import ThreadingHTTPServer

import pytest
from sqlalchemy import text

from mock_api import server as mock_server
from sales_etl import load, quality
from scripts import generate_data as gen

pytestmark = pytest.mark.e2e
TEST_DB = os.getenv("TEST_DATABASE_URL", "")


@pytest.fixture(scope="module")
def engine():
    if not TEST_DB:
        pytest.skip("TEST_DATABASE_URL not set")
    eng = load.get_engine(TEST_DB)
    try:
        with eng.connect():
            pass
    except Exception as exc:
        pytest.skip(f"test database not reachable: {exc}")
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def prefect_harness():
    from prefect.testing.utilities import prefect_test_harness

    with prefect_test_harness():
        yield


@pytest.fixture
def clean_db(engine):
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS dw, staging, etl CASCADE"))
    return engine


@pytest.fixture
def api(tmp_path, monkeypatch):
    products = gen.gen_products(random.Random(1))
    products_file = tmp_path / "products.json"
    products_file.write_text(json.dumps(products), encoding="utf-8")
    monkeypatch.setattr(mock_server, "PRODUCTS_FILE", products_file)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", products
    httpd.shutdown()


@pytest.fixture
def workspace(tmp_path, monkeypatch, api):
    """Sources in temp dirs + env pointing the pipeline at them. Returns (dirs, products, customer_ids)."""
    base_url, products = api
    dirs = {name: tmp_path / name for name in ("incoming", "archive", "quarantine")}
    for d in dirs.values():
        d.mkdir()
    customers = gen.gen_customers(random.Random(2))
    customers_file = tmp_path / "customers.csv"
    gen.write_csv(customers_file, list(customers[0]), customers)

    for key, value in {
        "DATABASE_URL": TEST_DB,
        "API_BASE_URL": base_url,
        "API_KEY": "",
        "INCOMING_DIR": str(dirs["incoming"]),
        "ARCHIVE_DIR": str(dirs["archive"]),
        "QUARANTINE_DIR": str(dirs["quarantine"]),
        "CUSTOMERS_FILE": str(customers_file),
        "MAX_REJECT_RATIO": "0.20",
        "FRESHNESS_MAX_AGE_DAYS": "3",
    }.items():
        monkeypatch.setenv(key, value)
    return dirs, products, [c["customer_id"] for c in customers]


def _write_day(dirs, products, customer_ids, day, orders=60, mutate=None):
    rows = gen.gen_sales_day(random.Random(day.isoformat()), day, products, customer_ids, orders)
    if mutate:
        rows = [mutate(r) if any(r.values()) else r for r in rows]
    gen.write_csv(dirs["incoming"] / f"sales_{day.isoformat()}.csv", gen.SALES_HEADER, rows)


def _scalar(engine, sql):
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar()


def test_daily_run_loads_validates_archives_and_is_incremental(clean_db, prefect_harness, workspace):
    from sales_etl.pipeline import sales_etl_flow

    dirs, products, customer_ids = workspace
    yesterday = date.today() - timedelta(days=1)
    for day in (yesterday - timedelta(days=1), yesterday):
        _write_day(dirs, products, customer_ids, day)

    first = sales_etl_flow()
    assert first["status"] == "success"
    assert first["files_processed"] == 2
    assert first["rows_loaded"] > 0 and first["rows_rejected"] > 0  # messy rows were rejected, not loaded
    assert list(dirs["incoming"].glob("*.csv")) == []
    assert len(list(dirs["archive"].rglob("*.csv"))) == 2

    engine = clean_db
    assert _scalar(engine, "SELECT COUNT(*) FROM dw.fact_sales") == first["rows_loaded"]
    assert _scalar(engine, "SELECT COUNT(*) FROM etl.rejected_rows") == first["rows_rejected"]
    assert _scalar(engine, "SELECT COUNT(*) FROM etl.processed_files") == 2
    # Both the pre-load data-quality checks and the post-load warehouse SQL tests were recorded and passed.
    assert _scalar(engine, "SELECT COUNT(*) FROM etl.dq_results WHERE check_name LIKE 'sql:%'") == 10
    assert _scalar(engine, "SELECT COUNT(*) FROM etl.dq_results WHERE NOT passed AND severity = 'error'") == 0

    # Next day: nothing new -> no-op; a new file -> only that file is processed.
    assert sales_etl_flow()["status"] == "no_new_data"
    _write_day(dirs, products, customer_ids, date.today())
    third = sales_etl_flow()
    assert third["status"] == "success" and third["files_processed"] == 1
    statuses = _scalar(engine, "SELECT string_agg(status, ',' ORDER BY started_at) FROM etl.pipeline_runs")
    assert statuses == "success,no_new_data,success"


def test_bad_batch_is_quarantined_and_nothing_is_loaded(clean_db, prefect_harness, workspace):
    from sales_etl.pipeline import sales_etl_flow

    dirs, products, customer_ids = workspace

    def negative_quantity(row):
        return {**row, "quantity": "-1"}

    _write_day(dirs, products, customer_ids, date.today() - timedelta(days=1), mutate=negative_quantity)

    with pytest.raises(quality.DataQualityError, match="reject_ratio"):
        sales_etl_flow()

    engine = clean_db
    assert len(list(dirs["quarantine"].rglob("*.csv"))) == 1
    assert list(dirs["incoming"].glob("*.csv")) == []
    assert _scalar(engine, "SELECT COUNT(*) FROM dw.fact_sales") == 0
    assert _scalar(engine, "SELECT status FROM etl.pipeline_runs") == "failed_quality"
    assert _scalar(engine, "SELECT COUNT(*) FROM etl.processed_files") == 0
