"""CLI tests. The database-backed ones need TEST_DATABASE_URL."""

import os

import pytest
from sqlalchemy import text

from sales_etl import load
from sales_etl.__main__ import build_parser, main

TEST_DB = os.getenv("TEST_DATABASE_URL", "")


def test_parser_knows_every_command():
    parser = build_parser()
    assert parser.parse_args(["run", "--force"]).force is True
    assert parser.parse_args(["serve", "--cron", "*/5 * * * *"]).cron == "*/5 * * * *"
    for command in ("init-db", "validate"):
        assert parser.parse_args([command]).command == command
    with pytest.raises(SystemExit):
        parser.parse_args(["unknown"])


def test_missing_database_url_is_a_clear_error(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "")  # empty, not deleted: loading .env never overrides a set variable
    assert main(["validate"]) == 2
    assert "DATABASE_URL is not set" in capsys.readouterr().err


def test_unreachable_database_is_a_clear_error(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://nobody@127.0.0.1:1/none")
    assert main(["init-db"]) == 2
    assert "cannot reach the database" in capsys.readouterr().err


@pytest.mark.integration
def test_init_db_then_validate_against_postgres(monkeypatch, capsys):
    if not TEST_DB:
        pytest.skip("TEST_DATABASE_URL not set")
    engine = load.get_engine(TEST_DB)
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS dw, staging, etl CASCADE"))
    except Exception as exc:
        pytest.skip(f"test database not reachable: {exc}")
    finally:
        engine.dispose()
    monkeypatch.setenv("DATABASE_URL", TEST_DB)

    assert main(["init-db"]) == 0
    assert main(["validate"]) == 0
    out = capsys.readouterr().out
    assert "warehouse schema ready" in out
    assert "10/10 warehouse SQL tests passed" in out
