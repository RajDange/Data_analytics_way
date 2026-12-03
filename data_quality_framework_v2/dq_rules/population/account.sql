-- Denominator for CUSTOMER_ACCOUNT rules: all customer accounts.
-- Must return ORG_ID, TOTAL (one row per OU). Account level has no OU, so ORG_ID is NULL (-> Unassigned).
SELECT NULL AS ORG_ID, COUNT(*) AS TOTAL
FROM incorta_source_tables__hz_cust_accounts_all
