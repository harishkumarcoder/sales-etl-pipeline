-- Sales data warehouse: star schema (dw), transient staging (staging), pipeline audit (etl).
-- Idempotent: safe to run on every pipeline start.

CREATE SCHEMA IF NOT EXISTS dw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS etl;

-- ---------------------------------------------------------------- dimensions
CREATE TABLE IF NOT EXISTS dw.dim_date (
    date_key INTEGER PRIMARY KEY,          -- yyyymmdd
    full_date DATE NOT NULL UNIQUE,
    year SMALLINT NOT NULL,
    quarter SMALLINT NOT NULL,
    month SMALLINT NOT NULL,
    month_name TEXT NOT NULL,
    day SMALLINT NOT NULL,
    day_of_week SMALLINT NOT NULL,            -- ISO: 1 = Monday
    day_name TEXT NOT NULL,
    is_weekend BOOLEAN NOT NULL
);

-- SCD type 1. Rows with is_inferred = TRUE were created from a sale whose customer
-- was not in the master file yet (late-arriving dimension); the next master load fills them in.
CREATE TABLE IF NOT EXISTS dw.dim_customer (
    customer_key SERIAL PRIMARY KEY,
    customer_id TEXT NOT NULL UNIQUE,
    first_name TEXT,
    last_name TEXT,
    email TEXT,
    country TEXT,
    segment TEXT,
    signup_date DATE,
    is_inferred BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dw.dim_product (
    product_key SERIAL PRIMARY KEY,
    product_id TEXT NOT NULL UNIQUE,
    product_name TEXT,
    category TEXT,
    brand TEXT,
    list_price_usd NUMERIC(12, 2),
    is_active BOOLEAN,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------- fact
-- Grain: one order line. The natural key (order_id, line_no) makes reloads idempotent (upsert).
CREATE TABLE IF NOT EXISTS dw.fact_sales (
    order_id TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    date_key INTEGER NOT NULL REFERENCES dw.dim_date (date_key),
    customer_key INTEGER NOT NULL REFERENCES dw.dim_customer (customer_key),
    product_key INTEGER NOT NULL REFERENCES dw.dim_product (product_key),
    store_id TEXT,
    payment_method TEXT,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(14, 2) NOT NULL CHECK (unit_price > 0),
    currency CHAR(3) NOT NULL,
    fx_rate_to_usd NUMERIC(18, 8) NOT NULL,
    discount_pct NUMERIC(5, 4) NOT NULL DEFAULT 0 CHECK (discount_pct >= 0 AND discount_pct < 1),
    gross_amount NUMERIC(16, 2) NOT NULL,
    discount_amount NUMERIC(16, 2) NOT NULL,
    net_amount NUMERIC(16, 2) NOT NULL,
    net_amount_usd NUMERIC(16, 2) NOT NULL,
    source_file TEXT,
    run_id UUID NOT NULL,
    loaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (order_id, line_no)
);
CREATE INDEX IF NOT EXISTS ix_fact_sales_date ON dw.fact_sales (date_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_customer ON dw.fact_sales (customer_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_product ON dw.fact_sales (product_key);

-- ----------------------------------------------------------- pipeline audit
CREATE TABLE IF NOT EXISTS etl.pipeline_runs (
    run_id UUID PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL,      -- running | success | no_new_data | failed_quality | failed_validation | failed
    files_processed INTEGER DEFAULT 0,
    rows_extracted INTEGER DEFAULT 0,
    rows_rejected INTEGER DEFAULT 0,
    rows_loaded INTEGER DEFAULT 0,
    error TEXT
);

-- Files already loaded, by content hash: a re-dropped file with the same content is skipped.
CREATE TABLE IF NOT EXISTS etl.processed_files (
    file_hash TEXT PRIMARY KEY,
    file_name TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    run_id UUID NOT NULL REFERENCES etl.pipeline_runs (run_id),
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS etl.rejected_rows (
    id BIGSERIAL PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES etl.pipeline_runs (run_id),
    source_file TEXT,
    reason TEXT NOT NULL,
    raw_record JSONB NOT NULL,
    rejected_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_rejected_rows_run ON etl.rejected_rows (run_id);

CREATE TABLE IF NOT EXISTS etl.dq_results (
    id BIGSERIAL PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES etl.pipeline_runs (run_id),
    check_name TEXT NOT NULL,
    table_name TEXT NOT NULL,
    severity TEXT NOT NULL,          -- error | warn
    passed BOOLEAN NOT NULL,
    failed_rows INTEGER NOT NULL DEFAULT 0,
    detail TEXT,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_dq_results_run ON etl.dq_results (run_id);

-- ------------------------------------------------------------ analytics views
CREATE OR REPLACE VIEW dw.v_daily_sales AS
SELECT
    d.full_date,
    COUNT(DISTINCT f.order_id) AS orders,
    SUM(f.quantity) AS units,
    SUM(f.net_amount_usd) AS revenue_usd,
    ROUND(SUM(f.net_amount_usd) / NULLIF(COUNT(DISTINCT f.order_id), 0), 2) AS avg_order_value_usd
FROM dw.fact_sales AS f
INNER JOIN dw.dim_date AS d ON f.date_key = d.date_key
GROUP BY d.full_date;

CREATE OR REPLACE VIEW dw.v_sales_by_category AS
SELECT
    d.year,
    d.month,
    p.category,
    COUNT(DISTINCT f.order_id) AS orders,
    SUM(f.quantity) AS units,
    SUM(f.net_amount_usd) AS revenue_usd
FROM dw.fact_sales AS f
INNER JOIN dw.dim_date AS d ON f.date_key = d.date_key
INNER JOIN dw.dim_product AS p ON f.product_key = p.product_key
GROUP BY d.year, d.month, p.category;

CREATE OR REPLACE VIEW dw.v_sales_by_country AS
SELECT
    COALESCE(c.country, 'Unknown') AS country,
    COUNT(DISTINCT f.order_id) AS orders,
    SUM(f.net_amount_usd) AS revenue_usd
FROM dw.fact_sales AS f
INNER JOIN dw.dim_customer AS c ON f.customer_key = c.customer_key
GROUP BY COALESCE(c.country, 'Unknown');
