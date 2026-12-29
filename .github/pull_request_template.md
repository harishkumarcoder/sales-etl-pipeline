## What and why

<!-- What does this change do, and why is it needed? Link the issue: Closes #123 -->

## Type of change

- [ ] Bug fix
- [ ] New feature (pipeline step, data-quality check, SQL test, ...)
- [ ] Refactor / tooling / docs
- [ ] Breaking change (warehouse schema, CLI, configuration)

## How it was tested

<!-- Commands you ran and what you saw. -->

- [ ] `make check` (lint, format, SQL lint, security) passes
- [ ] `make test` passes (unit + integration + e2e, with Postgres running)
- [ ] Ran the pipeline locally: `python -m sales_etl run` then `python -m sales_etl validate`

## Checklist

- [ ] No secrets, credentials, real customer data or internal URLs in code, tests, fixtures or logs
- [ ] New behaviour is covered by tests; new warehouse rules have a test in `sql/tests/`
- [ ] Schema changes are idempotent (`CREATE ... IF NOT EXISTS`) and documented in `docs/architecture.md`
- [ ] Dependency changes went through `make lock` (pinned in `requirements*.txt`)
- [ ] README / docs / CHANGELOG updated where behaviour changed
