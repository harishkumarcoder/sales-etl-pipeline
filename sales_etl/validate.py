"""Warehouse SQL tests: assertions that run against the loaded warehouse.

Each file in sql/tests/ is a SELECT that returns the rows violating one rule, so a passing
test returns zero rows (the same convention dbt uses for data tests). They run after every
load and on demand with `python -m sales_etl validate`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import Engine

SQL_TESTS_DIR = Path(__file__).resolve().parents[1] / "sql" / "tests"


class WarehouseValidationError(RuntimeError):
    def __init__(self, failed: list[SqlTestResult]):
        self.failed = failed
        super().__init__("warehouse SQL tests failed: " + ", ".join(r.name for r in failed))


@dataclass
class SqlTestResult:
    name: str
    description: str
    failing_rows: int
    sample: list[dict] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.failing_rows == 0


def _load(path: Path) -> tuple[str, str]:
    """Return (description from the leading comment, query without trailing semicolon)."""
    text = path.read_text(encoding="utf-8")
    description = " ".join(line.removeprefix("--").strip() for line in text.splitlines() if line.startswith("--"))
    # Comments are dropped: they are documentation, and a stray "%" in one would be read by the driver.
    query = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    return description, query.strip().rstrip(";")


def run_sql_tests(engine: Engine, tests_dir: Path = SQL_TESTS_DIR, sample_size: int = 3) -> list[SqlTestResult]:
    results = []
    for path in sorted(tests_dir.glob("*.sql")):
        description, query = _load(path)
        query = query.replace("%", "%%")  # psycopg2 treats % as a placeholder marker
        # The SQL comes from version-controlled files in this repo, never from user input.
        count_sql = f"SELECT COUNT(*) FROM (\n{query}\n) AS violations"  # noqa: S608  # nosec B608
        sample_sql = f"SELECT * FROM (\n{query}\n) AS violations LIMIT {int(sample_size)}"  # noqa: S608  # nosec B608
        with engine.connect() as conn:
            # exec_driver_sql: no bind-parameter parsing, so regex classes like [:space:] are safe.
            failing = conn.exec_driver_sql(count_sql).scalar_one()
            sample = [dict(r._mapping) for r in conn.exec_driver_sql(sample_sql)] if failing else []
        results.append(SqlTestResult(path.stem, description, int(failing), sample))
    return results


def format_results(results: list[SqlTestResult]) -> str:
    width = max((len(r.name) for r in results), default=10)
    lines = []
    for r in results:
        status = "PASS" if r.passed else f"FAIL ({r.failing_rows} rows)"
        lines.append(f"{r.name:<{width}}  {status}")
        if not r.passed:
            lines.append(f"{'':<{width}}  rule: {r.description}")
            lines.extend(f"{'':<{width}}  e.g. {row}" for row in r.sample)
    passed = sum(r.passed for r in results)
    lines.append(f"{passed}/{len(results)} warehouse SQL tests passed")
    return "\n".join(lines)
