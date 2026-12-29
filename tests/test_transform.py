import pandas as pd
import pytest

from sales_etl.transform import clean_customers, clean_products, clean_sales, parse_dates, parse_numeric

from .conftest import make_sales, sales_row


def test_parse_dates_handles_every_supported_format():
    out = parse_dates(pd.Series(["2026-12-20", "12/20/2026", "2026/12/20", "20-Dec-2026", "garbage", ""]))
    assert list(out[:4].dt.date.astype(str)) == ["2026-12-20"] * 4
    assert out[4:].isna().all()


def test_parse_numeric_strips_currency_symbols_and_thousands():
    out = parse_numeric(pd.Series(["$1,234.50", " 7 ", "abc", ""]))
    assert out[0] == 1234.5 and out[1] == 7
    assert out[2:].isna().all()


def test_clean_row_is_typed_and_enriched(fx, product_ids):
    res = clean_sales(
        make_sales(sales_row(currency=" eur ", unit_price="$20.00", discount_pct="0.25")), product_ids, fx
    )
    row = res.clean.iloc[0]
    assert res.rejected.empty
    assert row["currency"] == "EUR"
    assert row["store_id"] == "S01" and row["payment_method"] == "card"
    assert row["gross_amount"] == 40.0
    assert row["discount_amount"] == 10.0
    assert row["net_amount"] == 30.0
    assert row["net_amount_usd"] == pytest.approx(37.5)  # 30 EUR / 0.8
    assert row["fx_rate_to_usd"] == pytest.approx(1.25)
    assert row["date_key"] == 20261220


def test_whole_number_discount_is_treated_as_percent(fx, product_ids):
    res = clean_sales(make_sales(sales_row(discount_pct="15")), product_ids, fx)
    assert res.clean.iloc[0]["discount_pct"] == pytest.approx(0.15)


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"order_id": ""}, "missing_order_id"),
        ({"order_date": "not-a-date"}, "invalid_order_date"),
        ({"quantity": "-2"}, "invalid_quantity"),
        ({"quantity": "1.5"}, "invalid_quantity"),
        ({"unit_price": "0"}, "invalid_unit_price"),
        ({"discount_pct": "abc"}, "invalid_discount"),
        ({"discount_pct": "100"}, "invalid_discount"),
        ({"currency": "XYZ"}, "unknown_currency"),
        ({"product_id": "P9999"}, "unknown_product"),
    ],
)
def test_bad_rows_are_rejected_with_a_reason(fx, product_ids, override, reason):
    res = clean_sales(make_sales(sales_row(), sales_row(**{"order_id": "ORD-2", **override})), product_ids, fx)
    assert len(res.clean) == 1
    assert res.rejected["reason"].tolist() == [reason]
    # The rejected record keeps its original raw values for investigation.
    assert res.rejected.iloc[0]["source_file"] == "sales_test.csv"


def test_blank_rows_dropped_and_duplicates_keep_last(fx, product_ids):
    blank = dict.fromkeys(sales_row(), "")
    res = clean_sales(make_sales(sales_row(quantity="1"), blank, sales_row(quantity="3")), product_ids, fx)
    assert len(res.clean) == 1 and res.clean.iloc[0]["quantity"] == 3
    assert res.stats["blank_rows"] == 1 and res.stats["duplicates_removed"] == 1


def test_missing_customer_becomes_guest(fx, product_ids):
    res = clean_sales(make_sales(sales_row(customer_id="")), product_ids, fx)
    assert res.clean.iloc[0]["customer_id"] == "GUEST"


def test_clean_customers_normalises_and_dedupes():
    raw = pd.DataFrame(
        [
            {
                "customer_id": "c1",
                "first_name": "maya",
                "last_name": "lee",
                "email": "  Maya.Lee@Example.com ",
                "country": "usa",
                "signup_date": "2024-01-02",
                "segment": "consumer",
            },
            {
                "customer_id": "C2",
                "first_name": "Ravi",
                "last_name": "Patel",
                "email": "not-an-email",
                "country": "deutschland",
                "signup_date": "01/05/2024",
                "segment": "Corporate",
            },
            {
                "customer_id": "C1",
                "first_name": "Maya",
                "last_name": "Lee",
                "email": "maya.lee@example.com",
                "country": "US",
                "signup_date": "2024-01-02",
                "segment": "Corporate",
            },
        ]
    )
    out = clean_customers(raw).set_index("customer_id")
    assert list(out.index) == ["C2", "C1"]
    assert out.loc["C1", "segment"] == "Corporate"  # last record wins
    assert out.loc["C1", "email"] == "maya.lee@example.com"
    assert out.loc["C1", "country"] == "United States"
    assert out.loc["C2", "country"] == "Germany"
    assert pd.isna(out.loc["C2", "email"])  # invalid email nulled
    assert str(out.loc["C2", "signup_date"]) == "2024-01-05"


def test_clean_products_maps_api_fields():
    raw = pd.DataFrame(
        [
            {
                "id": "p1",
                "name": " Kettle ",
                "category": "  home & kitchen ",
                "brand": "Casa",
                "price": "19.999",
                "active": False,
            }
        ]
    )
    row = clean_products(raw).iloc[0]
    assert row["product_id"] == "P1" and row["product_name"] == "Kettle"
    assert row["category"] == "Home & Kitchen"
    assert row["list_price_usd"] == 20.0 and not row["is_active"]
