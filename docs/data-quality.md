# Data quality

Quality is enforced at four layers:

1. **Cleaning rules** (transform): repair what can be repaired, reject the rest *with a reason*.
2. **Pre-load gate** (22 checks, `sales_etl/quality.py`): decides if the batch may be loaded.
3. **Load reconciliation** (`sales_etl/load.py`): what reached the warehouse must equal what was staged.
4. **Warehouse SQL tests** (`sql/tests/*.sql`): assertions over the whole warehouse after every load.

Every result is stored, so data quality can be queried over time:

```sql
SELECT r.started_at, d.table_name, d.check_name, d.severity, d.passed, d.failed_rows, d.detail
FROM etl.dq_results d JOIN etl.pipeline_runs r USING (run_id)
WHERE NOT d.passed ORDER BY r.started_at DESC;
```

## Cleaning rules

| Problem in source | Rule | Outcome |
|---|---|---|
| Blank rows | dropped | counted in `blank_rows` |
| Mixed date formats (`2026-12-23`, `12/23/2026`, `2026/12/23`, `23-Dec-2026`) | parsed in order | `invalid_order_date` if none match |
| Prices like `$1,234.50` | strip `$`, `,` and spaces | `invalid_unit_price` if not positive |
| Currency `" eur "` | trim + uppercase | `unknown_currency` if no FX rate |
| Discount `15` meaning 15% | values > 1 divided by 100 | `invalid_discount` if not in [0, 1) or unparseable |
| Quantity ≤ 0 or fractional | - | `invalid_quantity` |
| Product not in catalog API | - | `unknown_product` |
| Missing customer | mapped to `GUEST` | kept |
| Customer not in master file | kept; inferred dimension member | warning |
| Duplicate `(order_id, line_no)` | keep last | counted in `duplicates_removed` |
| Country spellings (`usa`, `U.S.`, `US`) | mapping to `United States` etc. | - |
| Emails with case or spaces; invalid emails | lowercase + trim; invalid → NULL | warning if NULL |
| Customer listed twice | keep last record | - |

Rejected rows keep their **original raw values** in `etl.rejected_rows.raw_record` (JSONB).

## Pre-load gate

`error` checks block the load (the batch is quarantined); `warn` checks are recorded and the load continues.

| Table | Check | Severity |
|---|---|---|
| sales | row_count ≥ 1 | error |
| sales | not_null on keys, date, customer, product, quantity, price, currency, amount | error |
| sales | unique `(order_id, line_no)` | error |
| sales | quantity in [1, 1000] | error |
| sales | unit_price ≥ 0.01 | error |
| sales | discount_pct in [0, 0.9] | error |
| sales | currency in FX rates | error |
| sales | product_id → products | error |
| sales | customer_id → customers (excluding GUEST) | warn |
| sales | amounts reconcile (gross = qty × price, net = gross − discount) | error |
| sales | no future dates | error |
| sales | freshness: latest date ≤ `FRESHNESS_MAX_AGE_DAYS` old | warn |
| sales | reject ratio ≤ `MAX_REJECT_RATIO` | error |
| sales | line value ≤ 50,000 USD (outliers) | warn |
| customers | row_count ≥ 1 | error |
| customers | unique customer_id | error |
| customers | email not null | warn |
| customers | country not null | warn |
| products | row_count ≥ 1 | error |
| products | unique product_id | error |
| products | not_null name, category, price | error |
| products | list_price ≥ 0.01 | error |

## Load reconciliation

Inside the load transaction: `COUNT(*)` and `SUM(net_amount_usd)` for the current `run_id` must equal
the staged batch. A mismatch (e.g. a dimension join dropping rows) raises `LoadReconciliationError` and
rolls back the entire load.

## Warehouse SQL tests

Each file returns the rows that break one rule; zero rows means pass. Run them any time with
`python -m sales_etl validate` (exit code 1 on failure).

| Test | Rule |
|---|---|
| `01_fact_foreign_keys` | every fact row has its date, customer and product |
| `02_fact_amounts_reconcile` | gross, discount, net and USD amounts add up |
| `03_fact_positive_values` | quantity, price and FX rate > 0; revenue ≥ 0 |
| `04_fact_no_future_dates` | no sale after today |
| `05_fact_has_audited_run` | every fact row belongs to a recorded pipeline run |
| `06_dim_date_consistent` | date_key, month, is_weekend agree with full_date |
| `07_dim_customer_valid_email` | emails lowercase and well formed |
| `08_dim_product_complete` | products have name, category, positive price |
| `09_view_daily_sales_reconciles` | reporting view total = fact total |
| `10_dim_customer_inferred_ratio` | inferred customers ≤ 10% (otherwise the master feed is broken) |

To add a rule, add `sql/tests/NN_name.sql` with a leading `--` comment describing it. It's picked up
automatically by the flow, the CLI, the integration tests and CI.

## Thresholds

| Variable | Default | Meaning |
|---|---|---|
| `MAX_REJECT_RATIO` | `0.10` | max share of rows rejected before the batch is quarantined |
| `FRESHNESS_MAX_AGE_DAYS` | `3` | warn when the newest sale is older than this |
