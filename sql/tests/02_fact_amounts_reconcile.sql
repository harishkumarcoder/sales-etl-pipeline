-- Amounts must add up: gross = quantity * unit_price, net = gross - discount,
-- net_usd = net * fx_rate_to_usd (to the cent, allowing for rounding).
SELECT
    order_id,
    line_no,
    quantity,
    unit_price,
    gross_amount,
    discount_amount,
    net_amount,
    net_amount_usd
FROM dw.fact_sales
WHERE
    ABS(quantity * unit_price - gross_amount) > 0.01
    OR ABS(gross_amount - discount_amount - net_amount) > 0.01
    OR ABS(net_amount * fx_rate_to_usd - net_amount_usd) > 0.02
