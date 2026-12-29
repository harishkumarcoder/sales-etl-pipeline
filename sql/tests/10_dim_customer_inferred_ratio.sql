-- Inferred customers (late-arriving) are expected, but more than 10 percent means the master feed is broken.
SELECT
    inferred,
    total
FROM (
    SELECT
        COUNT(*) FILTER (WHERE is_inferred) AS inferred,
        COUNT(*) AS total
    FROM dw.dim_customer
    WHERE customer_id != 'GUEST'
) AS counts
WHERE total > 0 AND inferred > 0.10 * total
