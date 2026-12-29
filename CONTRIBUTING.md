# Contributing

Thanks for helping improve the sales ETL pipeline. This guide covers local setup, the workflow for a
change, and the standards a pull request must meet.

## Local setup

Prerequisites: **Python 3.11+**, **Docker** (with Compose), **git**. `make` is optional: Windows users can run
`.\scripts\dev.ps1 <task>`, which has the same tasks.

```bash
git clone https://github.com/harishkumarcoder/sales-etl-pipeline.git
cd sales-etl-pipeline
make setup        # Windows: .\scripts\dev.ps1 setup
                  # creates .venv, installs pinned dev deps, installs git hooks, creates .env
# edit .env: set POSTGRES_PASSWORD and use the same password in DATABASE_URL / TEST_DATABASE_URL
make up           # PostgreSQL :5433, mock API :8000, Prefect UI :4200
make data         # synthetic sample data
make run          # run the pipeline once
make test         # unit + integration + end-to-end tests
```

Run `make help` (or `.\scripts\dev.ps1 help`) to see every task.

> **Windows with Application Control / Smart App Control:** if importing Prefect fails with
> *"An Application Control policy has blocked this file"* (`_whenever` or `chardet`), reinstall those two
> packages without their compiled extensions:
> `$env:WHENEVER_NO_BUILD_RUST_EXT=1; pip install --force-reinstall --no-deps --no-binary whenever,chardet whenever chardet`

## Workflow

1. Open an issue first for anything bigger than a small fix, so the approach can be agreed.
2. Branch from `main`: `feat/<short-name>`, `fix/<short-name>` or `docs/<short-name>`.
3. Make the change **with tests** (see below).
4. Run `make check` and `make test` locally. The pre-commit hooks run lint, format and the secret scan on
   every commit.
5. Commit using [Conventional Commits](https://www.conventionalcommits.org/): `feat: add returns feed`,
   `fix: handle empty FX payload`, `docs: ...`, `test: ...`, `chore: ...`.
6. Open a pull request and fill in the template. CI must be green before review.

## Standards

**Code**
- Formatting and linting: `ruff` (configuration in `pyproject.toml`), line length 120.
- Keep the layers separate: `extract` reads sources, `transform` is pure pandas (no I/O), `quality`
  decides pass or fail, `load` is the only module that writes to the warehouse, and `pipeline` only orchestrates.
- Configuration comes from environment variables via `sales_etl/config.py`; never hard-code paths,
  URLs or credentials.

**Tests**: add them at the right level:

| Change | Test it with |
|---|---|
| Cleaning or transformation rule | unit test in `tests/test_transform.py` |
| Data-quality check | unit test in `tests/test_quality.py` |
| Load / SQL / schema behaviour | `@pytest.mark.integration` test in `tests/test_load_integration.py` |
| Flow wiring, new pipeline step | `@pytest.mark.e2e` test in `tests/test_e2e.py` |
| New warehouse rule | a `sql/tests/NN_name.sql` file that returns the violating rows (zero rows = pass) |

Coverage must stay at or above **90%** (CI enforces it).

**SQL**
- Postgres dialect, uppercase keywords, linted by `sqlfluff` (`.sqlfluff`).
- DDL in `sql/schema.sql` must stay idempotent (`IF NOT EXISTS`, `CREATE OR REPLACE VIEW`).

**Dependencies**
- Add direct dependencies to `pyproject.toml`, then run `make lock` to re-pin `requirements*.txt`.
  Commit both. Never edit the lockfiles by hand.

**Data and secrets**
- Only synthetic data. No real customer data, credentials, tokens or internal URLs in code, tests,
  fixtures, screenshots or issue text.

## Reporting bugs and security issues

- Bugs and ideas: open an issue using the templates.
- Security vulnerabilities: report privately; see [SECURITY.md](SECURITY.md).

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE) and
that you will follow the [Code of Conduct](CODE_OF_CONDUCT.md).
