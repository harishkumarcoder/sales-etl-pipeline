"""Integration tests against a real PostgreSQL (the `sales_dw_test` database from docker-compose).

Skipped automatically when the database is not reachable.
"""

import os
import uuid

import pandas as pd
import pytest
from sqlalchemy import text

from sales_etl import load
from sales_etl.transform import clean_customers, clean_products, clean_sales

from .conftest import make_sales, sales_row

pytestmark = pytest.mark.integration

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
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS dw, staging, etl CASCADE"))
    load.init_schema(eng)
    load.init_schema(eng)  # schema script must be re-runnable
    yield eng
    eng.dispose()


def _batch(fx, product_ids, *rows):
    sales = clean_sales(make_sales(*rows), product_ids, fx).clean
    customers = clean_customers(
        pd.DataFrame(
            [
                {
                    "customer_id": "C10000",
                    "first_name": "Maya",
                    "last_name": "Lee",
                    "email": "m@x.io",
                    "country": "IN",
                    "signup_date": "2024-01-01",
                    "segment": "Consumer",
                }
            ]
        )
    )
    products = clean_products(
        pd.DataFrame(
            [
                {"id": p, "name": f"Item {p}", "category": "Books", "brand": "B", "price": 9.5, "active": True}
                for p in sorted(product_ids)
            ]
        )
    )
    return customers, products, sales


def _run(engine, customers, products, sales, files=()):
    run_id = str(uuid.uuid4())
    load.start_run(engine, run_id)
    stats = load.load_to_warehouse(engine, run_id, customers, products, sales, list(files))
    load.finish_run(engine, run_id, "success", rows_loaded=stats["sales_loaded"])
    return run_id, stats


def _scalar(engine, sql):
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar()


def test_load_is_idempotent_and_builds_star_schema(engine, fx, product_ids):
    batch = _batch(
        fx,
        product_ids,
        sales_row(),
        sales_row(line_no="2", product_id="P1001", currency="EUR"),
        sales_row(order_id="ORD-9", customer_id=""),
    )  # guest
    files = [{"file_hash": "abc", "file_name": "sales_test.csv", "row_count": 3}]

    _, first = _run(engine, *batch, files=files)
    assert first == {"customers_upserted": 1, "products_upserted": 2, "sales_loaded": 3}

    _, second = _run(engine, *batch, files=files)
    assert second["sales_loaded"] == 3  # rows updated, not duplicated
    assert second["customers_upserted"] == 0 and second["products_upserted"] == 0  # unchanged dims untouched
    assert _scalar(engine, "SELECT COUNT(*) FROM dw.fact_sales") == 3
    assert _scalar(engine, "SELECT COUNT(*) FROM dw.dim_date") == 1
    assert _scalar(engine, "SELECT is_inferred FROM dw.dim_customer WHERE customer_id = 'GUEST'") is True
    assert _scalar(engine, "SELECT country FROM dw.dim_customer WHERE customer_id = 'C10000'") == "India"
    assert float(_scalar(engine, "SELECT SUM(revenue_usd) FROM dw.v_daily_sales")) == pytest.approx(20 + 25 + 20)
    assert load.processed_file_hashes(engine) == {"abc"}
    assert _scalar(engine, "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'staging'") == 0


def test_inferred_customer_is_completed_by_master_load(engine, fx, product_ids):
    customers, products, sales = _batch(fx, product_ids, sales_row(order_id="ORD-20", customer_id="C77777"))
    _run(engine, customers, products, sales)
    assert _scalar(engine, "SELECT is_inferred FROM dw.dim_customer WHERE customer_id = 'C77777'") is True

    late = pd.concat(
        [
            customers,
            clean_customers(
                pd.DataFrame(
                    [
                        {
                            "customer_id": "C77777",
                            "first_name": "Late",
                            "last_name": "Arrival",
                            "email": "l@a.io",
                            "country": "fr",
                            "signup_date": "2026-12-01",
                            "segment": "Consumer",
                        }
                    ]
                )
            ),
        ],
        ignore_index=True,
    )
    _run(engine, late, products, sales)
    assert _scalar(engine, "SELECT is_inferred FROM dw.dim_customer WHERE customer_id = 'C77777'") is False
    assert _scalar(engine, "SELECT country FROM dw.dim_customer WHERE customer_id = 'C77777'") == "France"


def test_failed_load_rolls_back_everything(engine, fx, product_ids):
    # A sale whose product is missing from the product dimension would be silently dropped by the
    # fact join; the post-load reconciliation must catch it and roll back the whole transaction.
    customers, products, sales = _batch(
        fx,
        product_ids,
        sales_row(order_id="ORD-RB", customer_id="C55555"),
        sales_row(order_id="ORD-RB", line_no="2", product_id="P1001"),
    )
    products = products[products["product_id"] != "P1001"]
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM dw.fact_sales WHERE product_key IN "
                "(SELECT product_key FROM dw.dim_product WHERE product_id = 'P1001')"
            )
        )
        conn.execute(text("DELETE FROM dw.dim_product WHERE product_id = 'P1001'"))
    before = _scalar(engine, "SELECT COUNT(*) FROM dw.fact_sales")
    run_id = str(uuid.uuid4())
    load.start_run(engine, run_id)
    with pytest.raises(load.LoadReconciliationError):
        load.load_to_warehouse(engine, run_id, customers, products, sales, [])
    assert _scalar(engine, "SELECT COUNT(*) FROM dw.fact_sales") == before
    assert _scalar(engine, "SELECT COUNT(*) FROM dw.dim_customer WHERE customer_id = 'C55555'") == 0


def test_warehouse_sql_tests_pass_then_catch_corruption(engine, fx, product_ids):
    from sales_etl.validate import format_results, run_sql_tests

    customers, products, sales = _batch(fx, product_ids, sales_row(order_id="ORD-SQL"))
    _run(engine, customers, products, sales)
    results = {r.name: r for r in run_sql_tests(engine)}
    assert len(results) == 10
    assert all(r.passed for r in results.values()), format_results(list(results.values()))

    # Corrupt one fact row behind the pipeline's back: the amount and audit tests must catch it.
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE dw.fact_sales SET net_amount = net_amount + 5, "
                "run_id = CAST('00000000-0000-0000-0000-000000000000' AS uuid) "
                "WHERE order_id = 'ORD-SQL'"
            )
        )
    try:
        failed = {r.name for r in run_sql_tests(engine) if not r.passed}
        assert failed == {
            "02_fact_amounts_reconcile",
            "05_fact_has_audited_run",
            "09_view_daily_sales_reconciles",
        } or failed == {"02_fact_amounts_reconcile", "05_fact_has_audited_run"}
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM dw.fact_sales WHERE order_id = 'ORD-SQL'"))
