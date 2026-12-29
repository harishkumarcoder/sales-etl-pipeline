"""Transform: clean, validate, standardise and enrich the raw extracts.

Rows that cannot be repaired are not dropped silently: they come back as `rejected`
with a reason, and the pipeline stores them in etl.rejected_rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from .extract import SALES_COLUMNS

GUEST_CUSTOMER_ID = "GUEST"
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
COUNTRY_MAP = {
    "us": "United States",
    "usa": "United States",
    "u.s.": "United States",
    "united states": "United States",
    "uk": "United Kingdom",
    "gb": "United Kingdom",
    "united kingdom": "United Kingdom",
    "in": "India",
    "india": "India",
    "de": "Germany",
    "germany": "Germany",
    "deutschland": "Germany",
    "fr": "France",
    "france": "France",
    "ca": "Canada",
    "canada": "Canada",
}


@dataclass
class SalesTransformResult:
    clean: pd.DataFrame
    rejected: pd.DataFrame
    stats: dict = field(default_factory=dict)


# ---------------------------------------------------------------- helpers
def parse_dates(values: pd.Series) -> pd.Series:
    """Parse a text column that mixes several known date formats; unparseable -> NaT."""
    text = values.astype(str).str.strip()
    out = pd.to_datetime(pd.Series(pd.NaT, index=text.index))
    for fmt in DATE_FORMATS:
        out = out.fillna(pd.to_datetime(text, format=fmt, errors="coerce"))
    return out


def parse_numeric(values: pd.Series) -> pd.Series:
    """'$1,234.50' -> 1234.5; blank or garbage -> NaN."""
    cleaned = values.astype(str).str.replace(r"[$,\s]", "", regex=True)
    return pd.to_numeric(cleaned, errors="coerce")


def normalize_country(value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    key = str(value).strip().lower()
    return COUNTRY_MAP.get(key, str(value).strip().title())


# ------------------------------------------------------------------- sales
def clean_sales(raw: pd.DataFrame, valid_product_ids: set[str], fx_rates: dict[str, float]) -> SalesTransformResult:
    """Clean raw sales lines.

    fx_rates: units of currency per 1 USD (as returned by the API).
    """
    df = raw.copy()
    for col in SALES_COLUMNS:
        df[col] = df[col].fillna("").astype(str).str.strip()
    rows_in = len(df)

    blank = (df[SALES_COLUMNS] == "").all(axis=1)
    df = df[~blank].copy()

    df["order_id"] = df["order_id"].str.upper()
    df["product_id"] = df["product_id"].str.upper()
    df["currency"] = df["currency"].str.upper()
    df["customer_id"] = df["customer_id"].str.upper().mask(df["customer_id"] == "", GUEST_CUSTOMER_ID)
    df["store_id"] = df["store_id"].str.upper()
    df["payment_method"] = df["payment_method"].str.lower()

    order_date = parse_dates(df["order_date"])
    line_no = parse_numeric(df["line_no"])
    qty = parse_numeric(df["quantity"])
    price = parse_numeric(df["unit_price"])
    disc_raw = parse_numeric(df["discount_pct"])
    # Some stores export 15 meaning 15%; normalise to a 0-1 fraction.
    disc = disc_raw.fillna(0.0)
    disc = disc.where(disc <= 1, disc / 100)

    reason = pd.Series("", index=df.index, dtype=object)

    def flag(mask: pd.Series, why: str) -> None:
        nonlocal reason
        reason = reason.mask(mask.fillna(True).astype(bool) & (reason == ""), why)

    flag(df["order_id"] == "", "missing_order_id")
    flag(line_no.isna() | (line_no % 1 != 0) | (line_no < 1), "invalid_line_no")
    flag(order_date.isna(), "invalid_order_date")
    flag(qty.isna() | (qty <= 0) | (qty % 1 != 0), "invalid_quantity")
    flag(price.isna() | (price <= 0), "invalid_unit_price")
    flag(((df["discount_pct"] != "") & disc_raw.isna()) | (disc < 0) | (disc >= 1), "invalid_discount")
    flag(~df["currency"].isin(list(fx_rates)), "unknown_currency")
    flag(~df["product_id"].isin(list(valid_product_ids)), "unknown_product")

    bad = reason != ""
    rejected = raw.loc[df.index[bad]].copy()
    rejected["reason"] = reason[bad].values

    good = df[~bad].copy()
    good["order_date"] = order_date[~bad].dt.normalize()
    good["line_no"] = line_no[~bad].astype("int64")
    good["quantity"] = qty[~bad].astype("int64")
    good["unit_price"] = price[~bad].round(2)
    good["discount_pct"] = disc[~bad].round(4)

    # Duplicate lines (same order_id + line_no, e.g. a POS re-export): keep the last one seen.
    before = len(good)
    good = good.drop_duplicates(subset=["order_id", "line_no"], keep="last")
    duplicates = before - len(good)

    units_per_usd = good["currency"].map(fx_rates).astype(float)
    good["fx_rate_to_usd"] = (1.0 / units_per_usd).round(8)
    good["gross_amount"] = (good["quantity"] * good["unit_price"]).round(2)
    good["discount_amount"] = (good["gross_amount"] * good["discount_pct"]).round(2)
    good["net_amount"] = (good["gross_amount"] - good["discount_amount"]).round(2)
    good["net_amount_usd"] = (good["net_amount"] / units_per_usd).round(2)
    good["date_key"] = good["order_date"].dt.strftime("%Y%m%d").astype("int64")

    columns = [
        "order_id",
        "line_no",
        "order_date",
        "date_key",
        "customer_id",
        "product_id",
        "store_id",
        "payment_method",
        "quantity",
        "unit_price",
        "currency",
        "fx_rate_to_usd",
        "discount_pct",
        "gross_amount",
        "discount_amount",
        "net_amount",
        "net_amount_usd",
        "source_file",
    ]
    clean = good[columns].sort_values(["order_date", "order_id", "line_no"]).reset_index(drop=True)

    stats = {
        "rows_in": rows_in,
        "blank_rows": int(blank.sum()),
        "rejected": len(rejected),
        "duplicates_removed": duplicates,
        "rows_out": len(clean),
        "reject_reasons": rejected["reason"].value_counts().to_dict(),
    }
    return SalesTransformResult(clean=clean, rejected=rejected.reset_index(drop=True), stats=stats)


# --------------------------------------------------------------- customers
def clean_customers(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    for col in df.columns:
        df[col] = df[col].fillna("").astype(str).str.strip()
    df["customer_id"] = df["customer_id"].str.upper()
    df = df[df["customer_id"] != ""]

    df["first_name"] = df["first_name"].str.title().replace("", None)
    df["last_name"] = df["last_name"].str.title().replace("", None)
    email = df["email"].str.lower()
    df["email"] = email.where(email.str.match(EMAIL_RE), None)
    df["country"] = df["country"].map(normalize_country)
    df["segment"] = df["segment"].str.title().replace("", None)
    df["signup_date"] = parse_dates(df["signup_date"]).dt.date

    # The master file can list a customer twice after an update: the last record wins.
    df = df.drop_duplicates(subset=["customer_id"], keep="last")
    cols = ["customer_id", "first_name", "last_name", "email", "country", "segment", "signup_date"]
    return df[cols].reset_index(drop=True)


# ---------------------------------------------------------------- products
def clean_products(raw: pd.DataFrame) -> pd.DataFrame:
    """Map the API's product payload onto the warehouse's product columns."""
    if raw.empty:
        return pd.DataFrame(columns=["product_id", "product_name", "category", "brand", "list_price_usd", "is_active"])
    df = pd.DataFrame(
        {
            "product_id": raw["id"].astype(str).str.strip().str.upper(),
            "product_name": raw["name"].astype(str).str.strip(),
            "category": raw["category"].astype(str).str.strip().str.title(),
            "brand": raw.get("brand", pd.Series(None, index=raw.index)).astype(str).str.strip(),
            "list_price_usd": pd.to_numeric(raw["price"], errors="coerce").round(2),
            "is_active": raw.get("active", pd.Series(True, index=raw.index)).fillna(True).astype(bool),
        }
    )
    df = df[df["product_id"] != ""]
    return df.drop_duplicates(subset=["product_id"], keep="last").reset_index(drop=True)
