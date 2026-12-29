-- Every fact row must point at an existing date, customer and product.
SELECT
    f.order_id,
    f.line_no
FROM dw.fact_sales AS f
LEFT JOIN dw.dim_date AS d ON f.date_key = d.date_key
LEFT JOIN dw.dim_customer AS c ON f.customer_key = c.customer_key
LEFT JOIN dw.dim_product AS p ON f.product_key = p.product_key
WHERE d.date_key IS NULL OR c.customer_key IS NULL OR p.product_key IS NULL
