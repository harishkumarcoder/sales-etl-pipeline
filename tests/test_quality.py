from datetime import date

import pandas as pd

from sales_etl import quality as q
from sales_etl.transform import clean_customers, clean_products, clean_sales

from .conftest import make_sales, sales_row

AS_OF = date(2026, 12, 21)


def _inputs(fx, product_ids, *rows):
    sales = clean_sales(make_sales(*rows), product_ids, fx).clean
    customers = clean_customers(
        pd.DataFrame(
            [
                {
                    "customer_id": "C10000",
                    "first_name": "A",
                    "last_name": "B",
                    "email": "a@b.co",
                    "country": "US",
                    "signup_date": "2024-01-01",
                    "segment": "Consumer",
                }
            ]
        )
    )
    products = clean_products(
        pd.DataFrame([{"id": p, "name": "n", "category": "c", "brand": "b", "price": 5} for p in sorted(product_ids)])
    )
    return sales, customers, products


def _run(sales, customers, products, rejected=0, fx=("USD", "EUR", "INR")):
    return q.run_quality_checks(
        sales, customers, products, rejected, fx, max_reject_ratio=0.1, freshness_max_age_days=3, as_of=AS_OF
    )


def test_clean_batch_passes(fx, product_ids):
    report = _run(*_inputs(fx, product_ids, sales_row(), sales_row(line_no="2")))
    assert report.passed, report.to_markdown()
    assert not report.warnings


def test_high_reject_ratio_blocks_the_load(fx, product_ids):
    report = _run(*_inputs(fx, product_ids, sales_row()), rejected=5)
    assert not report.passed
    assert [r.check_name for r in report.errors] == ["reject_ratio"]


def test_unknown_customer_is_only_a_warning(fx, product_ids):
    report = _run(*_inputs(fx, product_ids, sales_row(customer_id="C99999")))
    assert report.passed
    assert any("customer_id" in r.check_name for r in report.warnings)


def test_future_dates_and_stale_data_detected(fx, product_ids):
    future = _run(*_inputs(fx, product_ids, sales_row(order_date="2026-12-25")))
    assert any(r.check_name.startswith("no_future") for r in future.errors)
    stale = _run(*_inputs(fx, product_ids, sales_row(order_date="2026-11-01")))
    assert stale.passed and any(r.check_name == "freshness" for r in stale.warnings)


def test_empty_batch_fails(fx, product_ids):
    sales, customers, products = _inputs(fx, product_ids, sales_row())
    report = _run(sales.iloc[0:0], customers, products)
    assert any(r.check_name == "row_count" for r in report.errors)


def test_individual_checks():
    df = pd.DataFrame({"k": [1, 1, 2], "v": [5, None, 50], "c": ["USD", "EUR", "ZZZ"]})
    assert q.check_unique(df, "t", ["k"]).failed_rows == 2
    assert q.check_not_null(df, "t", ["v"]).failed_rows == 1
    assert q.check_range(df.dropna(), "t", "v", 0, 10).failed_rows == 1
    assert q.check_accepted_values(df, "t", "c", {"USD", "EUR"}).failed_rows == 1
    assert q.check_referential(df, "t", "k", [1], "ref").failed_rows == 1
    assert q.check_reject_ratio(90, 10, 0.1).passed and not q.check_reject_ratio(89, 11, 0.1).passed
    bad_amounts = pd.DataFrame(
        {"quantity": [2], "unit_price": [10.0], "gross_amount": [20.0], "discount_amount": [1.0], "net_amount": [20.0]}
    )
    assert not q.check_amounts_reconcile(bad_amounts).passed


def test_dq_error_names_failed_checks(fx, product_ids):
    report = _run(*_inputs(fx, product_ids, sales_row()), rejected=5)
    assert "sales.reject_ratio" in str(q.DataQualityError(report))
