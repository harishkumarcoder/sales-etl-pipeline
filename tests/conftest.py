from pathlib import Path

import pandas as pd
import pytest
from dotenv import load_dotenv

from sales_etl.extract import SALES_COLUMNS

# Local runs pick up TEST_DATABASE_URL from .env; in CI it comes from the workflow environment.
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

FX = {"USD": 1.0, "EUR": 0.8, "INR": 80.0}
PRODUCTS = {"P1000", "P1001"}


def sales_row(**overrides) -> dict:
    row = {
        "order_id": "ORD-1",
        "line_no": "1",
        "order_date": "2026-12-20",
        "customer_id": "C10000",
        "product_id": "P1000",
        "quantity": "2",
        "unit_price": "10.00",
        "currency": "USD",
        "discount_pct": "0",
        "store_id": "s01",
        "payment_method": "CARD",
        "source_file": "sales_test.csv",
    }
    row.update(overrides)
    return row


def make_sales(*rows: dict) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=[*SALES_COLUMNS, "source_file"]).astype(str)


@pytest.fixture
def fx():
    return dict(FX)


@pytest.fixture
def product_ids():
    return set(PRODUCTS)
