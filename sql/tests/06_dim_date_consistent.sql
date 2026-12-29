-- The date dimension's derived attributes must agree with full_date.
SELECT
    date_key,
    full_date
FROM dw.dim_date
WHERE
    date_key != CAST(TO_CHAR(full_date, 'YYYYMMDD') AS INTEGER)
    OR month != EXTRACT(MONTH FROM full_date)
    OR is_weekend != (EXTRACT(ISODOW FROM full_date) IN (6, 7))
