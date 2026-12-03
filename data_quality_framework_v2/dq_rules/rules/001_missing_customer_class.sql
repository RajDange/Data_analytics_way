WITH ValidationData AS
(
    SELECT DISTINCT

        /* ============================================================
           1. Business-facing identifiers
           ============================================================ */
        hca.ACCOUNT_NUMBER,
        hca.ACCOUNT_NAME,
        hp.PARTY_NAME,
        hp.PARTY_NUMBER,

        /* ============================================================
           2. Site / OU routing
           ============================================================ */
        hps.PARTY_SITE_NUMBER AS SITE_NUMBER,
        hcas.ORG_ID,
        hou.OU_NAME,

        /* ============================================================
           3. Technical identifiers
           ============================================================ */
        hca.CUST_ACCOUNT_ID,
        hca.PARTY_ID,
        hcas.CUST_ACCT_SITE_ID,
        hcas.PARTY_SITE_ID,
        hps.LOCATION_ID,

        /* ============================================================
           4. Status information
           ============================================================ */
        hca.STATUS AS ACCOUNT_STATUS,
        hcas.STATUS AS SITE_STATUS,
        hps.STATUS AS PARTY_SITE_STATUS,

        /* ============================================================
           5. Validation-specific information
           ============================================================ */
        xea.ATTRIBUTE_GROUP_ID,
        xea.C_EXT_ATTR12 AS CUSTOMER_CLASS_1,
        xea.C_EXT_ATTR13 AS CUSTOMER_CLASS_2,

        CASE
            WHEN
                NULLIF(
                    LTRIM(RTRIM(xea.C_EXT_ATTR12)),
                    ''
                ) IS NULL

                AND

                NULLIF(
                    LTRIM(RTRIM(xea.C_EXT_ATTR13)),
                    ''
                ) IS NULL

            THEN
                'MISSING CUSTOMER_CLASS_1 AND CUSTOMER_CLASS_2'


            WHEN
                NULLIF(
                    LTRIM(RTRIM(xea.C_EXT_ATTR12)),
                    ''
                ) IS NULL

            THEN
                'MISSING CUSTOMER_CLASS_1'


            WHEN
                NULLIF(
                    LTRIM(RTRIM(xea.C_EXT_ATTR13)),
                    ''
                ) IS NULL

            THEN
                'MISSING CUSTOMER_CLASS_2'

        END AS MISSING_CUSTOMER_CLASS


    FROM incorta_source_tables__hz_cust_accounts_all hca


    /* ================================================================
       Preserve original Party join
       ================================================================ */
    LEFT JOIN incorta_source_tables__hz_parties hp
        ON TRY_CAST(hca.PARTY_ID AS VARCHAR(100))
         = TRY_CAST(hp.PARTY_ID AS VARCHAR(100))


    /* ================================================================
       Preserve original Attribute Group 4 join EXACTLY

       IMPORTANT:
       Group 4 is joined at CUSTOMER ACCOUNT level.
       Do not introduce CUST_ACCT_SITE_ID or ORG_ID here.
       ================================================================ */
    LEFT JOIN incorta_source_tables__xxar_customer_ext_attr xea
        ON TRY_CAST(hca.CUST_ACCOUNT_ID AS VARCHAR(100))
         = TRY_CAST(xea.CUST_ACCOUNT_ID AS VARCHAR(100))

       AND TRY_CAST(
               xea.ATTRIBUTE_GROUP_ID AS VARCHAR(20)
           ) = '4'


    /* ================================================================
       Preserve original Account -> Site join EXACTLY

       IMPORTANT:
       This is independent from the Group 4 record.
       ================================================================ */
    LEFT JOIN incorta_source_tables__hz_cust_acct_sites_all hcas
        ON TRY_CAST(hca.CUST_ACCOUNT_ID AS VARCHAR(100))
         = TRY_CAST(hcas.CUST_ACCOUNT_ID AS VARCHAR(100))


    /* ================================================================
       Party Site

       Added only for template enrichment.

       LEFT JOIN means it cannot eliminate an original exception.
       ================================================================ */
    LEFT JOIN incorta_source_tables__hz_party_sites hps
        ON TRY_CAST(hcas.PARTY_SITE_ID AS VARCHAR(100))
         = TRY_CAST(hps.PARTY_SITE_ID AS VARCHAR(100))


    /* ================================================================
       Preserve original OU relationship
       ================================================================ */
    LEFT JOIN incorta_source_tables__hr_operating_units hou
        ON TRY_CAST(hcas.ORG_ID AS VARCHAR(100))
         = TRY_CAST(hou.ORGANIZATION_ID AS VARCHAR(100))


    /* ================================================================
       Preserve original validation EXACTLY
       ================================================================ */
    WHERE
        NULLIF(
            LTRIM(RTRIM(xea.C_EXT_ATTR12)),
            ''
        ) IS NULL

        OR

        NULLIF(
            LTRIM(RTRIM(xea.C_EXT_ATTR13)),
            ''
        ) IS NULL
)

SELECT DISTINCT

    /* ============================================================
       1. Business-facing identifiers
       ============================================================ */
    ACCOUNT_NUMBER,
    ACCOUNT_NAME,
    PARTY_NAME,
    PARTY_NUMBER,

    /* ============================================================
       2. Site / OU routing
       ============================================================ */
    SITE_NUMBER,
    ORG_ID,
    OU_NAME,

    /* ============================================================
       3. Technical identifiers
       ============================================================ */
    CUST_ACCOUNT_ID,
    PARTY_ID,
    CUST_ACCT_SITE_ID,
    PARTY_SITE_ID,
    LOCATION_ID,

    /* ============================================================
       4. Status information
       ============================================================ */
    ACCOUNT_STATUS,
    SITE_STATUS,
    PARTY_SITE_STATUS,

    /* ============================================================
       5. Validation-specific information
       ============================================================ */
    ATTRIBUTE_GROUP_ID,
    CUSTOMER_CLASS_1,
    CUSTOMER_CLASS_2,

    MISSING_CUSTOMER_CLASS AS [Validation Issue],

    /* ============================================================
       6. Standard DQ output
       ============================================================ */
    'Missing Customer Class 1 or Customer Class 2'
        AS DQ_RULE_NAME,

    CASE
        WHEN MISSING_CUSTOMER_CLASS =
            'MISSING CUSTOMER_CLASS_1 AND CUSTOMER_CLASS_2'
        THEN
            'CUSTOMER_CLASS_1 / CUSTOMER_CLASS_2'

        WHEN MISSING_CUSTOMER_CLASS =
            'MISSING CUSTOMER_CLASS_1'
        THEN
            'CUSTOMER_CLASS_1'

        ELSE
            'CUSTOMER_CLASS_2'
    END AS DQ_FIELD,


    CONCAT(
        'CUSTOMER_CLASS_1=',
        COALESCE(
            NULLIF(
                LTRIM(RTRIM(CUSTOMER_CLASS_1)),
                ''
            ),
            '<NULL>'
        ),

        '; CUSTOMER_CLASS_2=',

        COALESCE(
            NULLIF(
                LTRIM(RTRIM(CUSTOMER_CLASS_2)),
                ''
            ),
            '<NULL>'
        )
    ) AS DQ_CURRENT_VALUE,


    'Customer Class 1 and Customer Class 2 must both be populated'
        AS DQ_EXPECTED_VALUE,


    CASE
        WHEN MISSING_CUSTOMER_CLASS =
            'MISSING CUSTOMER_CLASS_1 AND CUSTOMER_CLASS_2'
        THEN
            'Populate Customer Class 1 and Customer Class 2'

        WHEN MISSING_CUSTOMER_CLASS =
            'MISSING CUSTOMER_CLASS_1'
        THEN
            'Populate Customer Class 1'

        ELSE
            'Populate Customer Class 2'
    END AS DQ_ACTION_REQUIRED,


    GETDATE()
        AS DQ_DETECTED_DATE

FROM ValidationData

ORDER BY
    ACCOUNT_NUMBER,
    ORG_ID,
    SITE_NUMBER,
    CUST_ACCT_SITE_ID;