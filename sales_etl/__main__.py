"""Command line entry point.

python -m sales_etl init-db            create schemas, tables and views
python -m sales_etl run [--force]      run the pipeline once, now
python -m sales_etl serve              run on the daily schedule (SCHEDULE_CRON / SCHEDULE_TIMEZONE)
python -m sales_etl validate           run the warehouse SQL tests (sql/tests/*.sql); exit 1 on failure
"""

from __future__ import annotations

import argparse
import logging
import sys


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sales_etl", description="Sales data ETL pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create the warehouse schema")
    run = sub.add_parser("run", help="run the pipeline once")
    run.add_argument("--force", action="store_true", help="reprocess files already loaded")
    serve = sub.add_parser("serve", help="serve the flow on its daily schedule")
    serve.add_argument("--cron", help="override SCHEDULE_CRON, e.g. '*/5 * * * *'")
    sub.add_parser("validate", help="run the warehouse SQL tests")
    return parser


def _dispatch(args: argparse.Namespace) -> int:
    from .config import get_settings

    settings = get_settings()

    if args.command == "init-db":
        from .load import get_engine, init_schema

        init_schema(get_engine(settings.database_url))
        print("warehouse schema ready")
    elif args.command == "run":
        from .pipeline import sales_etl_flow

        print(sales_etl_flow(force=args.force))
    elif args.command == "validate":
        from .load import get_engine
        from .validate import format_results, run_sql_tests

        results = run_sql_tests(get_engine(settings.database_url))
        print(format_results(results))
        return 0 if all(r.passed for r in results) else 1
    elif args.command == "serve":  # pragma: no cover - blocks forever; exercised manually and in docs
        from prefect.schedules import Cron

        from .pipeline import sales_etl_flow

        cron = args.cron or settings.schedule_cron
        print(f"serving 'daily-sales-etl' on cron '{cron}' ({settings.schedule_timezone}); Ctrl+C to stop")
        sales_etl_flow.serve(
            name="daily-sales-etl", schedules=[Cron(cron, timezone=settings.schedule_timezone)], tags=["etl", "sales"]
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    from sqlalchemy.exc import OperationalError

    from .config import ConfigError

    try:
        return _dispatch(args)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except OperationalError as exc:
        print(f"cannot reach the database: {exc.orig}".strip(), file=sys.stderr)
        print("is PostgreSQL running? try: docker compose up -d", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
