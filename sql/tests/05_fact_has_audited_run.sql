-- Every fact row must come from an audited pipeline run.
SELECT
    f.order_id,
    f.line_no,
    f.run_id
FROM dw.fact_sales AS f
LEFT JOIN etl.pipeline_runs AS r ON f.run_id = r.run_id
WHERE r.run_id IS NULL
