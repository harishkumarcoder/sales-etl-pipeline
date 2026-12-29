-- No sale may be dated in the future.
SELECT
    f.order_id,
    f.line_no,
    d.full_date
FROM dw.fact_sales AS f
INNER JOIN dw.dim_date AS d ON f.date_key = d.date_key
WHERE d.full_date > CURRENT_DATE
