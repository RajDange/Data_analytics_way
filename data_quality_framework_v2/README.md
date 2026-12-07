# Data Quality Framework v2 – template-based rules, T-SQL as-is

The functional team writes each rule as a **T-SQL query in a `.sql` file**, in one of the templates. The runner
executes the query **unchanged on the lakehouse SQL analytics endpoint**, the same engine the functional team tests on, so the
results match theirs. All rules load into **one issues table**, which feeds the Power BI drill-through.

All notebooks have the suffix `_v2` (the v1 notebooks with the same base names stay as they are). They are **Fabric Python notebooks** (Language = *Python*, not PySpark) with `Customer_MDM_PoC` as default lakehouse.

## Notebooks

| Notebook | Purpose | When |
|---|---|---|
| `00_dq_config_v2` | Paths, table names, **templates**, schemas, helpers | Never on its own – loaded with `%run` |
| `01_dq_setup_v2` | Cut-over: backs up and recreates the changed tables, creates the new ones and the rule folders | **Once** |
| `02_dq_rule_onboarding_v2` | Rule details → `dq_rule_catalog` (MERGE), with a test cell | When rules are added or changed |
| `03_dq_runner_v2` | Runs all active rules, writes issues, counts (overall + per OU), CSVs, OU dimension | Scheduled |
| `04_dq_export_tables_v2` | Loads each rule's CSV into `Exports.dq_rule_<id>` | Scheduled, after `03_v2` |
| `05_dq_rule_onboarding_csv_v2` | Functional team's `rule_catalog.csv` → checks → `dq_rule_catalog` (same MERGE as `02_v2`) | Scheduled, **first** in the pipeline |

## Rule files (`Files/dq_rules/`)

```
Files/dq_rules/
├── rules/        001_missing_customer_class.sql, ...   failure query, T-SQL exactly as written
└── population/   account.sql, site.sql, site_use.sql    denominator: returns ORG_ID, TOTAL
```
- **Failure query** returns the failing rows, using template column names where they apply. Extra columns are allowed: they go to the
  CSV and the `Exports` table but not to the issues table. `[Column Name]` with spaces becomes `COLUMN_NAME`.
- **Population query** returns `ORG_ID, TOTAL`, one row per OU. `ORG_ID` may be NULL; that row counts as "Unassigned" (-1).
  For a rule's per-OU pass rate to make sense, its failure query and its population query must fill `ORG_ID` the same way.
- **Counting:** failed = **rows returned** by the failure query; total = sum of `TOTAL`. A failure query should therefore
  return one row per record it counts, in the same unit as its population query.

## `dq_rule_catalog`

| Column | Example |
|---|---|
| `rule_id` | 1 (key, never reused) |
| `rule_name`, `rule_description` | |
| `object_name` | Customer Master |
| `level_name` | free text, e.g. CUSTOMER_ACCOUNT / CUSTOMER_SITE (label only) |
| `dimension_name` | Completeness (matches `dq_dimension`) |
| `sql_file` | 001_missing_customer_class.sql (in `rules/`) |
| `denominator_sql` | account (→ `population/account.sql`) |
| `severity`, `business_owner`, `is_active`, `created_ts`, `modified_ts` | |

## Templates and objects (one issues table per object)
`OBJECTS` in `00_dq_config_v2` maps each `object_name` to its template and its two issues tables:

```python
OBJECTS = {
    "Customer Master": (CUSTOMER_TEMPLATE, "dq_issues_current",          "dq_issues_history"),
    "Supplier Master": (SUPPLIER_TEMPLATE, "dq_issues_current_supplier", "dq_issues_history_supplier"),
}
```
- A rule fills the columns of **its object's template** that its query returns, matched by name after `[Column Name]`
  becomes `COLUMN_NAME`. Template columns it doesn't return stay blank; extra columns go only to the CSV and `Exports`.
- `object_name` must be a key of `OBJECTS`. A rule with an unknown object is logged as FAILED, and the CSV onboarding
  rejects it. `level_name` is free text, used as a label only.
- Run logs, OU logs, export files, CSVs and `dim_operating_unit` are shared by all objects.

**To add an object:**
1. Write its template list.
2. Add one line to `OBJECTS`.
3. Run **only Step 2** of `01_dq_setup_v2`, which creates its two tables.
4. Add its rules with that `object_name`. Rule IDs must be unique across all objects, e.g. a range per object.

**To add a column:** add it to the object's template. The current table is overwritten with the new schema, and the history
table is appended with schema merge. Renaming or removing a column breaks Power BI visuals that use it.

## Tables

| Table | Write | Content |
|---|---|---|
| `dq_rule_catalog` | MERGE (02) | Rules (see above) |
| `dq_issues_current` (+ one per object, see `OBJECTS`) | overwrite | Issues of the latest run: `RUN_ID, DQ_RULE_ID, OBJECT_NAME, LEVEL_NAME, DQ_DETECTED_DATE, DQ_ORG_ID` + all template columns (separate columns, text) |
| `dq_issues_history` (+ one per object) | append, partitioned by `DQ_DETECTED_DATE` | Same columns, every run. Retention `HISTORY_RETENTION_DAYS` |
| `dq_rule_run_log` | append | Per rule per run: `total_count` (denominator), `failed_count` (rows), `passed_count`, `pass_rate`, `status`, `error_message`, `duration_sec`, `sql_file`, `sql_hash`, `denominator_sql` |
| `dq_rule_run_log_ou` | append | Same counts per rule per run **per OU** (`org_id`, -1 = Unassigned). The OU rows add up to the overall row. |
| `dim_operating_unit` | overwrite | `org_id, ou_name, region, country` from `hr_operating_units`, `dq_ou_region_map`, every OU seen in the run, and -1 |
| `dq_export_files` | overwrite | One row per rule: CSV file name, SharePoint URL, row count, status |
| `dq_run` | append | One row per run: start / end (UTC), status, rules executed / errored |
| `Exports.dq_rule_<id>` | overwrite (04) | Full CSV content of the rule + `DQ_RULE_ID`, `DQ_EXPORTED_AT` |
| `Exports.export_table_log` | overwrite (04) | One row per rule: table, rows, status |

Unchanged from v1: `dq_dimension`, `dim_date`, `dq_ou_region_map`.
No longer used: `dq_customer_ou_map`, `dq_failed_records_current`, `dq_failed_records_history`. Remove them from the
semantic model first, then drop them.

`run_date` and `DQ_DETECTED_DATE` are dates in `TIMEZONE` (IST). Timestamp columns are stored in **UTC**.

## Steps

### One-time cut-over
1. **Import** the 5 notebooks (*Import → Notebook*) into the workspace. Keep the names. In each notebook, set
   **Language = Python** and attach `Customer_MDM_PoC` as the default lakehouse.
2. **`00_dq_config_v2`:** check `OU_SOURCE_SQL`, `SHAREPOINT_FOLDER_URL`, and `ISSUE_TEMPLATE` (add the site and site-use
   columns when you have them).
3. **`01_dq_setup_v2`:** set `CONFIRM_RECREATE = True` and run all cells. The old tables are copied to
   `Files/dq_backup/<timestamp>/`.
4. **Upload rule files:** in the lakehouse, open *Files → dq_rules → rules* and *population*, then *Upload*. The sample files are in
   this repo under `dq_rules/`.
5. **`02_dq_rule_onboarding_v2`:** list the rules, run the **test** cell and fix anything marked `ERROR`, then run the **MERGE** cell.
6. **`03_dq_runner_v2`:** run it manually once and check the result table at the end.
7. **`04_dq_export_tables_v2`:** run it manually once.
8. **Semantic model:** refresh the table schemas (*Edit tables*), remove the dropped columns and tables, add the new tables and relationships (see below).

### Daily pipeline
```
[Notebook] 05_dq_rule_onboarding_csv_v2 --on completion--> [Notebook] 03_dq_runner_v2 ─┬─> [Notebook] 04_dq_export_tables_v2
                                                                         └─> [Copy data] Files/dq_exports/latest/*.csv -> SharePoint
```
The v1 notebooks `04_dq_export` (CSV) and `05_dq_export_tables` are no longer needed: the runner writes the CSVs itself, and
`04_dq_export_tables_v2` reads them.

### Rules maintained by the functional team (CSV)
The functional team can manage rules with no notebook access. They edit files in `Files/dq_rules/`:
- `rules/*.sql` and `population/*.sql`: add or change the queries
- `rule_catalog.csv`: one row per rule, with the same columns as the catalog (without timestamps). It can be saved from
  Excel with `,` or `;`. `is_active` accepts true/false/yes/no/1/0.

On the next pipeline run, `05_dq_rule_onboarding_csv_v2` checks every row and MERGEs the valid ones. Invalid rows are skipped,
and the reasons are written to `Files/dq_rules/rule_catalog_errors.csv`, so the team can fix them themselves. The checks are:
- whole-number, unique `rule_id`
- the sql and population files exist
- valid `is_active`

Rules missing from the CSV are not deleted; set `is_active=false` to stop one. `02_v2` keeps working for manual changes,
but if a rule is maintained in both, the last one to run wins, so it's better to use one of them per rule.
The activity runs *on completion*, not *on success*, so a CSV problem never stops the daily run.

### Adding a rule later
1. Upload the `.sql` file, and if needed a new population file.
2. Add the rule in `02_v2`, run test + MERGE.
3. The next scheduled run picks it up.

## Semantic model changes
- **Remove:** `dq_failed_records_current`, `dq_failed_records_history`, `dq_customer_ou_map`.
- **Add:** `dq_issues_current`, and optionally `dq_issues_history`.
- **New relationships:** `dq_rule_catalog[rule_id]` → `dq_issues_current[DQ_RULE_ID]`, `dim_operating_unit[org_id]` → `dq_issues_current[DQ_ORG_ID]`, and optionally `dim_date[date]` → `dq_issues_history[DQ_DETECTED_DATE]`.
- **Relationships that don't change:** catalog → run log / run log OU / export files, `dim_date` → run logs, `dim_operating_unit` → run log OU, `dq_run` → run log, `dq_dimension` → catalog.
- **Measures:**
  - Unchanged: the run-log measures, because the column names are the same.
  - Change: `Failing Records (Current)` = `COUNTROWS(dq_issues_current)`.
  - Remove: `Records Failing > 30 Days` and `Avg Days Failing`.
- **Columns:** the Rule Audit table uses `sql_hash` instead of `rule_version`. New slicers: `object_name` and `level_name`.

## Source of truth
The notebooks in `notebooks/` are exported from Fabric, with outputs cleared, and are the source of truth.
To change them, edit them in Fabric, export them as .ipynb, and commit.
