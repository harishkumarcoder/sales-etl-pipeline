"""Data-quality checks run on the transformed data *before* anything is loaded.

Each check returns a CheckResult. A failed check with severity "error" blocks the load
(the batch is quarantined); a failed "warn" check is recorded and reported, and the load goes ahead.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import date

import pandas as pd

ERROR, WARN = "error", "warn"


@dataclass
class CheckResult:
    check_name: str
    table_name: str
    severity: str
    passed: bool
    failed_rows: int = 0
    detail: str = ""


@dataclass
class QualityReport:
    results: list[CheckResult] = field(default_factory=list)

    def add(self, result: CheckResult) -> None:
        self.results.append(result)

    @property
    def errors(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed and r.severity == ERROR]

    @property
    def warnings(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed and r.severity == WARN]

    @property
    def passed(self) -> bool:
        return not self.errors

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame([asdict(r) for r in self.results])

    def to_markdown(self) -> str:
        lines = ["| status | severity | table | check | failed rows | detail |", "|---|---|---|---|---|---|"]
        for r in self.results:
            status = "PASS" if r.passed else "FAIL"
            lines.append(
                f"| {status} | {r.severity} | {r.table_name} | {r.check_name} | {r.failed_rows} | {r.detail} |"
            )
        return "\n".join(lines)

    def summary(self) -> str:
        return (
            f"{len(self.results)} checks: {len(self.results) - len(self.errors) - len(self.warnings)} passed, "
            f"{len(self.warnings)} warnings, {len(self.errors)} errors"
        )


class DataQualityError(RuntimeError):
    def __init__(self, report: QualityReport):
        self.report = report
        failed = ", ".join(f"{r.table_name}.{r.check_name}" for r in report.errors)
        super().__init__(f"data-quality checks failed: {failed}")


# ------------------------------------------------------------- check library
def check_row_count(df: pd.DataFrame, table: str, min_rows: int = 1, severity: str = ERROR) -> CheckResult:
    n = len(df)
    return CheckResult(
        "row_count", table, severity, n >= min_rows, 0 if n >= min_rows else 1, f"{n} rows (min {min_rows})"
    )


def check_not_null(df: pd.DataFrame, table: str, columns: Iterable[str], severity: str = ERROR) -> CheckResult:
    columns = list(columns)
    nulls = df[columns].isna().sum()
    failed = int(nulls.sum())
    detail = ", ".join(f"{c}={int(n)}" for c, n in nulls.items() if n) or f"no nulls in {columns}"
    return CheckResult("not_null", table, severity, failed == 0, failed, detail)


def check_unique(df: pd.DataFrame, table: str, keys: list[str], severity: str = ERROR) -> CheckResult:
    dupes = int(df.duplicated(subset=keys, keep=False).sum())
    return CheckResult(
        f"unique({','.join(keys)})",
        table,
        severity,
        dupes == 0,
        dupes,
        f"{dupes} rows share a key" if dupes else "keys unique",
    )


def check_range(
    df: pd.DataFrame, table: str, column: str, min_value=None, max_value=None, severity: str = ERROR
) -> CheckResult:
    s = df[column]
    bad = pd.Series(False, index=df.index)
    if min_value is not None:
        bad |= s < min_value
    if max_value is not None:
        bad |= s > max_value
    n = int(bad.sum())
    return CheckResult(
        f"range({column})",
        table,
        severity,
        n == 0,
        n,
        f"expected [{min_value}, {max_value}]" + (f", {n} outside" if n else ""),
    )


def check_accepted_values(
    df: pd.DataFrame, table: str, column: str, allowed: Iterable, severity: str = ERROR
) -> CheckResult:
    allowed = set(allowed)
    bad = ~df[column].isin(allowed)
    n = int(bad.sum())
    sample = sorted(map(str, df.loc[bad, column].unique()))[:5]
    return CheckResult(
        f"accepted_values({column})",
        table,
        severity,
        n == 0,
        n,
        f"unexpected values {sample}" if n else f"all in {sorted(allowed)}",
    )


def check_referential(
    df: pd.DataFrame, table: str, column: str, reference: Iterable, ref_name: str, severity: str = ERROR
) -> CheckResult:
    missing = ~df[column].isin(set(reference))
    n = int(missing.sum())
    sample = sorted(map(str, df.loc[missing, column].unique()))[:5]
    return CheckResult(
        f"references({column}->{ref_name})",
        table,
        severity,
        n == 0,
        n,
        f"{df.loc[missing, column].nunique()} unknown keys e.g. {sample}" if n else "all keys found",
    )


def check_reject_ratio(rows_clean: int, rows_rejected: int, max_ratio: float, table: str = "sales") -> CheckResult:
    total = rows_clean + rows_rejected
    ratio = rows_rejected / total if total else 0.0
    return CheckResult(
        "reject_ratio", table, ERROR, ratio <= max_ratio, rows_rejected, f"{ratio:.2%} rejected (max {max_ratio:.0%})"
    )


def check_freshness(
    df: pd.DataFrame, table: str, date_column: str, max_age_days: int, as_of: date, severity: str = WARN
) -> CheckResult:
    if df.empty:
        return CheckResult("freshness", table, severity, False, 0, "no rows")
    latest = pd.to_datetime(df[date_column]).max().date()
    age = (as_of - latest).days
    return CheckResult(
        "freshness",
        table,
        severity,
        age <= max_age_days,
        0,
        f"latest {date_column} {latest} is {age} day(s) old (max {max_age_days})",
    )


def check_no_future_dates(
    df: pd.DataFrame, table: str, date_column: str, as_of: date, severity: str = ERROR
) -> CheckResult:
    future = pd.to_datetime(df[date_column]).dt.date > as_of
    n = int(future.sum())
    return CheckResult(
        f"no_future({date_column})",
        table,
        severity,
        n == 0,
        n,
        f"{n} rows dated after {as_of}" if n else f"none after {as_of}",
    )


def check_amounts_reconcile(df: pd.DataFrame, table: str = "sales", tolerance: float = 0.011) -> CheckResult:
    """net = gross - discount and gross = quantity * unit_price, to the cent."""
    off = ((df["gross_amount"] - df["discount_amount"] - df["net_amount"]).abs() > tolerance) | (
        (df["quantity"] * df["unit_price"] - df["gross_amount"]).abs() > tolerance
    )
    n = int(off.sum())
    return CheckResult(
        "amounts_reconcile",
        table,
        ERROR,
        n == 0,
        n,
        f"{n} rows where amounts do not add up" if n else "gross/discount/net consistent",
    )


# ------------------------------------------------------------- suite
def run_quality_checks(
    sales: pd.DataFrame,
    customers: pd.DataFrame,
    products: pd.DataFrame,
    rows_rejected: int,
    fx_currencies: Iterable[str],
    *,
    max_reject_ratio: float,
    freshness_max_age_days: int,
    as_of: date | None = None,
) -> QualityReport:
    as_of = as_of or date.today()
    report = QualityReport()

    # Sales (fact)
    report.add(check_row_count(sales, "sales"))
    report.add(
        check_not_null(
            sales,
            "sales",
            [
                "order_id",
                "line_no",
                "order_date",
                "customer_id",
                "product_id",
                "quantity",
                "unit_price",
                "currency",
                "net_amount_usd",
            ],
        )
    )
    report.add(check_unique(sales, "sales", ["order_id", "line_no"]))
    report.add(check_range(sales, "sales", "quantity", min_value=1, max_value=1000))
    report.add(check_range(sales, "sales", "unit_price", min_value=0.01))
    report.add(check_range(sales, "sales", "discount_pct", min_value=0, max_value=0.9))
    report.add(check_accepted_values(sales, "sales", "currency", fx_currencies))
    report.add(check_referential(sales, "sales", "product_id", products["product_id"], "products"))
    # Customers missing from the master become inferred members, so this is only a warning.
    report.add(
        check_referential(
            sales[sales["customer_id"] != "GUEST"],
            "sales",
            "customer_id",
            customers["customer_id"],
            "customers",
            severity=WARN,
        )
    )
    report.add(check_amounts_reconcile(sales))
    report.add(check_no_future_dates(sales, "sales", "order_date", as_of))
    report.add(check_freshness(sales, "sales", "order_date", freshness_max_age_days, as_of))
    report.add(check_reject_ratio(len(sales), rows_rejected, max_reject_ratio))
    # Outlier guard: a single line worth more than 50k USD is almost certainly a data error.
    report.add(check_range(sales, "sales", "net_amount_usd", min_value=0, max_value=50_000, severity=WARN))

    # Customers (dimension)
    report.add(check_row_count(customers, "customers"))
    report.add(check_unique(customers, "customers", ["customer_id"]))
    report.add(check_not_null(customers, "customers", ["email"], severity=WARN))
    report.add(check_not_null(customers, "customers", ["country"], severity=WARN))

    # Products (dimension)
    report.add(check_row_count(products, "products"))
    report.add(check_unique(products, "products", ["product_id"]))
    report.add(check_not_null(products, "products", ["product_name", "category", "list_price_usd"]))
    report.add(check_range(products, "products", "list_price_usd", min_value=0.01))
    return report
