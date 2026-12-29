-- Quantities and prices must be positive and revenue never negative.
SELECT
    order_id,
    line_no,
    quantity,
    unit_price,
    net_amount_usd
FROM dw.fact_sales
WHERE quantity <= 0 OR unit_price <= 0 OR net_amount_usd < 0 OR fx_rate_to_usd <= 0
