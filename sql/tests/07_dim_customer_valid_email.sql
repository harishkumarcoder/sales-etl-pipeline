-- Customer emails, when present, must be lowercase and well formed.
SELECT
    customer_id,
    email
FROM dw.dim_customer
WHERE
    email IS NOT NULL
    AND (email != LOWER(email) OR email !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$')
