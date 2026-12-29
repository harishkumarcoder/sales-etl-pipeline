-- Products must have a name, a category and a positive list price.
SELECT
    product_id,
    product_name,
    category,
    list_price_usd
FROM dw.dim_product
WHERE product_name IS NULL OR category IS NULL OR list_price_usd IS NULL OR list_price_usd <= 0
