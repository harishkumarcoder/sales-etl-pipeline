"""Extract: read daily sales CSV drops and the customer master file, and call the source REST API."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)

SALES_COLUMNS = [
    "order_id",
    "line_no",
    "order_date",
    "customer_id",
    "product_id",
    "quantity",
    "unit_price",
    "currency",
    "discount_pct",
    "store_id",
    "payment_method",
]
CUSTOMER_COLUMNS = ["customer_id", "first_name", "last_name", "email", "country", "signup_date", "segment"]


class SourceSchemaError(ValueError):
    """A source file or API payload is missing required fields."""


# ------------------------------------------------------------------------ files
def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def list_sales_files(incoming_dir: Path, pattern: str = "sales_*.csv") -> list[Path]:
    return sorted(incoming_dir.glob(pattern))


def _read_csv_as_text(path: Path, required: list[str]) -> pd.DataFrame:
    # Everything is read as text: typing happens in transform, where bad values become rejects
    # instead of crashing the read or being silently coerced.
    df = pd.read_csv(path, dtype=str, keep_default_na=False, skip_blank_lines=True)
    df.columns = [c.strip().lower() for c in df.columns]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise SourceSchemaError(f"{path.name}: missing required columns {missing}")
    return df


def read_sales_csv(path: Path) -> pd.DataFrame:
    df = _read_csv_as_text(path, SALES_COLUMNS)[SALES_COLUMNS].copy()
    df["source_file"] = path.name
    log.info("read %s rows from %s", len(df), path.name)
    return df


def read_customers_csv(path: Path) -> pd.DataFrame:
    return _read_csv_as_text(path, CUSTOMER_COLUMNS)[CUSTOMER_COLUMNS].copy()


# -------------------------------------------------------------------------- API
class SalesAPIClient:
    """Client for the product-catalog / FX API, with timeouts and retries with exponential backoff."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout: float = 10.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        retry = Retry(
            total=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
            respect_retry_after_header=True,
        )
        self.session.mount("http://", HTTPAdapter(max_retries=retry))
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.headers["Accept"] = "application/json"
        if api_key:
            self.session.headers["X-API-Key"] = api_key

    def _get(self, path: str, params: dict | None = None) -> dict:
        resp = self.session.get(f"{self.base_url}{path}", params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def fetch_products(self, page_size: int = 100) -> pd.DataFrame:
        records: list[dict] = []
        page = 1
        while True:
            payload = self._get("/api/v1/products", {"page": page, "page_size": page_size})
            if "data" not in payload:
                raise SourceSchemaError("products response has no 'data' field")
            records.extend(payload["data"])
            if page >= int(payload.get("total_pages", 1)):
                break
            page += 1
        log.info("fetched %s products over %s page(s)", len(records), page)
        df = pd.DataFrame.from_records(records)
        missing = [c for c in ("id", "name", "category", "price") if c not in df.columns]
        if records and missing:
            raise SourceSchemaError(f"products payload missing fields {missing}")
        return df

    def fetch_fx_rates(self, base: str = "USD") -> dict[str, float]:
        """Return units of each currency per 1 `base`."""
        payload = self._get("/api/v1/exchange-rates", {"base": base})
        rates = {str(k).upper(): float(v) for k, v in payload.get("rates", {}).items()}
        if not rates or rates.get(base.upper()) != 1.0:
            raise SourceSchemaError(f"FX payload invalid or missing base {base}: {payload!r:.200}")
        return rates
