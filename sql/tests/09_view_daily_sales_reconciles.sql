-- The reporting view must reconcile with the fact table (no rows lost or double counted).
WITH view_total AS (
    SELECT COALESCE(SUM(revenue_usd), 0) AS total
    FROM dw.v_daily_sales
),

fact_total AS (
    SELECT COALESCE(SUM(net_amount_usd), 0) AS total
    FROM dw.fact_sales
)

SELECT
    view_total.total AS view_revenue,
    fact_total.total AS fact_revenue
FROM view_total
CROSS JOIN fact_total
WHERE ABS(view_total.total - fact_total.total) > 0.01
