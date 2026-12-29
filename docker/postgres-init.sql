-- Runs once on first container start: a separate database for integration and end-to-end tests.
-- It is owned by the user that runs this script (POSTGRES_USER).
CREATE DATABASE sales_dw_test;
