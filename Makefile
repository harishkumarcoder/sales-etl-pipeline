# Developer tasks (Linux/macOS/WSL/Git Bash). On Windows PowerShell use: .\scripts\dev.ps1 <task>
PY ?= python
VENV ?= .venv
BIN := $(VENV)/bin
ifeq ($(OS),Windows_NT)
BIN := $(VENV)/Scripts
endif

.DEFAULT_GOAL := help
.PHONY: help setup lint format sql-lint security check test test-unit test-integration test-e2e coverage up down data run serve validate lock clean

help: ## list tasks
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-18s %s\n", $$1, $$2}'

setup: ## create the venv, install pinned deps and git hooks, create .env
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -r requirements-dev.txt
	$(BIN)/pre-commit install
	@test -f .env || cp .env.example .env

lint: ## ruff lint + format check
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

format: ## auto-format Python and SQL
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .
	$(BIN)/sqlfluff fix sql/

sql-lint: ## lint warehouse SQL (sqlfluff, postgres)
	$(BIN)/sqlfluff lint sql/

security: ## bandit + pip-audit
	$(BIN)/bandit -q -c pyproject.toml -r sales_etl mock_api scripts
	$(BIN)/pip-audit -r requirements.txt --progress-spinner off

check: lint sql-lint security ## everything CI checks before tests

test: ## all tests (integration/e2e need `make up`)
	$(BIN)/python -m pytest

test-unit: ## unit tests only, no database needed
	$(BIN)/python -m pytest -m "not integration and not e2e"

test-integration: ## PostgreSQL integration tests
	$(BIN)/python -m pytest -m integration

test-e2e: ## full Prefect flow end to end
	$(BIN)/python -m pytest -m e2e

coverage: ## tests with coverage report (fails under 90%)
	$(BIN)/python -m pytest --cov --cov-report=term-missing --cov-fail-under=90

up: ## start PostgreSQL, the mock API and the Prefect server
	docker compose up -d

down: ## stop the containers (data is kept in volumes)
	docker compose down

data: ## generate 7 days of messy sample data
	$(BIN)/python scripts/generate_data.py --days 7

run: ## run the pipeline once
	$(BIN)/python -m sales_etl run

serve: ## run the pipeline on its daily schedule
	$(BIN)/python -m sales_etl serve

validate: ## run the warehouse SQL tests
	$(BIN)/python -m sales_etl validate

lock: ## re-pin requirements*.txt from pyproject.toml (Linux, Python 3.12)
	docker run --rm -v "$(CURDIR):/src" -w /src python:3.12-slim sh -c "pip install -q pip-tools && pip-compile -q --strip-extras --no-emit-index-url -o requirements.txt pyproject.toml && pip-compile -q --strip-extras --no-emit-index-url --extra dev -c requirements.txt -o requirements-dev.txt pyproject.toml"

clean: ## remove caches and coverage output
	rm -rf .pytest_cache .ruff_cache .coverage coverage.xml htmlcov
	find . -name __pycache__ -type d -not -path "./$(VENV)/*" -prune -exec rm -rf {} +
