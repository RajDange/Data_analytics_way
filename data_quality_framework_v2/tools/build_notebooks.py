"""Builds the v2 DQ notebooks (Fabric *Python* notebooks: T-SQL via the SQL analytics endpoint, Delta via deltalake)."""
import json, os

OUT = "/home/claude/v2/notebooks"
os.makedirs(OUT, exist_ok=True)


def nb(cells):
    out = []
    for kind, src in cells:
        src = src.strip("\n")
        c = {"cell_type": kind, "metadata": {}, "source": src.splitlines(keepends=True)}
        if kind == "code":
            c["execution_count"] = None
            c["outputs"] = []
        out.append(c)
    return {"cells": out,
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"}},
            "nbformat": 4, "nbformat_minor": 5}


def save(name, cells):
    with open(f"{OUT}/{name}.ipynb", "w") as f:
        json.dump(nb(cells), f, indent=1)


# =====================================================================================================  00 config
save("00_dq_config_v2", [
("markdown", r'''
# 00 – DQ Config (shared, v2)
Loaded by every other DQ notebook with `%run 00_dq_config_v2`. Do not run on its own or schedule it.

**All notebooks in v2 are Python notebooks** (Language = Python, not PySpark), with `Customer_MDM_PoC` as default lakehouse.
'''),
("code", r'''
import os, re, time, uuid, hashlib, shutil
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow as pa
from deltalake import DeltaTable, write_deltalake

# ---------------- Lakehouse ----------------
LAKEHOUSE   = "Customer_MDM_PoC"
LH_ROOT     = "/lakehouse/default"                 # default-lakehouse mount in Fabric notebooks
FILES_ROOT  = f"{LH_ROOT}/Files"                    # files (CSV, .sql) use the mount
TABLES_MOUNT = f"{LH_ROOT}/Tables"                 # only for backups in 01_dq_setup

# Delta tables are written through OneLake (abfss), NOT the mount: the mount does not allow the rename a Delta commit needs.
# IDs are looked up automatically; if that fails, paste them from the lakehouse URL:
#   .../groups/<WORKSPACE_ID>/lakehouses/<LAKEHOUSE_ID>
WORKSPACE_ID = ""
LAKEHOUSE_ID = ""
if not WORKSPACE_ID:
    WORKSPACE_ID = notebookutils.runtime.context.get("currentWorkspaceId")
if not LAKEHOUSE_ID:
    LAKEHOUSE_ID = notebookutils.lakehouse.get(LAKEHOUSE).get("id")
TABLES_ROOT = f"abfss://{WORKSPACE_ID}@onelake.dfs.fabric.microsoft.com/{LAKEHOUSE_ID}/Tables"
DQ_SCHEMA   = "dq"
EXPORTS_SCHEMA = "Exports"

def tpath(name, schema=DQ_SCHEMA):                 # Delta table (OneLake path)
    return f"{TABLES_ROOT}/{schema}/{name}"

def tmount(path):                                  # same table as a local folder (backups only)
    return path.replace(TABLES_ROOT, TABLES_MOUNT)

# ---------------- Tables (same names as v1, so the semantic model keeps its tables) ----------------
T_CATALOG        = tpath("dq_rule_catalog")
T_RUN            = tpath("dq_run")
T_RUN_LOG        = tpath("dq_rule_run_log")
T_RUN_LOG_OU     = tpath("dq_rule_run_log_ou")
T_ISSUES_CURRENT = tpath("dq_issues_current")
T_ISSUES_HISTORY = tpath("dq_issues_history")
T_EXPORT_FILES   = tpath("dq_export_files")
T_DIM_OU         = tpath("dim_operating_unit")
T_EXPORT_LOG     = tpath("export_table_log", EXPORTS_SCHEMA)

# ---------------- Rule files ----------------
RULES_ROOT      = f"{FILES_ROOT}/dq_rules"
RULE_SQL_DIR    = f"{RULES_ROOT}/rules"            # failure queries, T-SQL as-is   (catalog: sql_file)
POPULATION_DIR  = f"{RULES_ROOT}/population"       # denominator queries            (catalog: denominator_sql)

# ---------------- CSV export (copied to SharePoint by the pipeline) ----------------
EXPORT_ROOT           = f"{FILES_ROOT}/dq_exports"
EXPORT_LATEST_DIR     = f"{EXPORT_ROOT}/latest"
EXPORT_ARCHIVE_DIR    = f"{EXPORT_ROOT}/archive"
EXPORT_FILE_PREFIX    = "DQ_Rule"
SHAREPOINT_FOLDER_URL = "https://YOUR-TENANT.sharepoint.com/sites/YOUR-SITE/Shared%20Documents/DQ%20Exports"

# ---------------- OU dimension ----------------
OU_SOURCE_SQL  = "SELECT ORGANIZATION_ID AS ORG_ID, OU_NAME FROM incorta_source_tables__hr_operating_units"
OU_REGION_SQL  = f"SELECT org_id AS ORG_ID, region AS REGION, country AS COUNTRY FROM [{DQ_SCHEMA}].[dq_ou_region_map]"
UNASSIGNED_ORG = -1                                # rows / totals without ORG_ID

# ---------------- Run settings ----------------
TIMEZONE               = "Asia/Kolkata"            # run_date and DQ_DETECTED_DATE use this zone
REPLACE_SAME_DAY_RUN   = True                      # rerun on the same day replaces that day's results
HISTORY_RETENTION_DAYS = 180                       # dq_issues_history + CSV archive folders

# ---------------- Template ----------------
# ONE template for all rules. Each rule fills the columns its query returns (matched by name, after
# [Column Name] -> COLUMN_NAME); template columns the query does not return stay blank; extra query columns are
# not loaded into dq_issues_current (they stay in the rule's CSV). level_name is free text (label / slicer only).
# To add a column: add its name to the list. DQ_DETECTED_DATE is set by the runner, so it is not listed here.
ISSUE_TEMPLATE = [
    # account
    "ACCOUNT_NUMBER", "ACCOUNT_NAME", "PARTY_NAME", "PARTY_NUMBER", "SITE_NUMBER", "ORG_ID", "OU_NAME",
    "CUST_ACCOUNT_ID", "PARTY_ID", "ACCOUNT_STATUS", "CUSTOMER_CLASS_CODE",
    # site            (add site columns here)
    # site use        (add site-use columns here)
    # DQ output
    "VALIDATION_ISSUE", "DQ_RULE_NAME", "DQ_FIELD", "DQ_CURRENT_VALUE", "DQ_EXPECTED_VALUE", "DQ_ACTION_REQUIRED",
]

# Columns the runner adds to every issue row
ISSUE_META_COLUMNS = ["RUN_ID", "DQ_RULE_ID", "OBJECT_NAME", "LEVEL_NAME", "DQ_DETECTED_DATE", "DQ_ORG_ID"]

def all_template_columns():                        # template columns once each, in list order
    return list(dict.fromkeys(ISSUE_TEMPLATE))

# ---------------- Table schemas (pyarrow) ----------------
TS = pa.timestamp("us", tz="UTC")                  # timestamps are stored in UTC

SCHEMA_CATALOG = pa.schema([
    ("rule_id", pa.int32()), ("rule_name", pa.string()), ("rule_description", pa.string()),
    ("object_name", pa.string()), ("level_name", pa.string()), ("dimension_name", pa.string()),
    ("sql_file", pa.string()), ("denominator_sql", pa.string()),
    ("severity", pa.string()), ("business_owner", pa.string()), ("is_active", pa.bool_()),
    ("created_ts", TS), ("modified_ts", TS),
])
SCHEMA_RUN = pa.schema([
    ("run_id", pa.string()), ("run_date", pa.date32()), ("start_ts", TS), ("end_ts", TS),
    ("status", pa.string()), ("rules_executed", pa.int32()), ("rules_errored", pa.int32()),
])
SCHEMA_RUN_LOG = pa.schema([
    ("run_id", pa.string()), ("run_date", pa.date32()), ("run_ts", TS), ("rule_id", pa.int32()),
    ("sql_file", pa.string()), ("sql_hash", pa.string()), ("denominator_sql", pa.string()),
    ("total_count", pa.int64()), ("failed_count", pa.int64()), ("passed_count", pa.int64()),
    ("pass_rate", pa.float64()), ("status", pa.string()), ("error_message", pa.string()),
    ("duration_sec", pa.float64()),
])
SCHEMA_RUN_LOG_OU = pa.schema([
    ("run_id", pa.string()), ("run_date", pa.date32()), ("run_ts", TS), ("rule_id", pa.int32()),
    ("org_id", pa.int32()), ("total_count", pa.int64()), ("failed_count", pa.int64()),
    ("passed_count", pa.int64()), ("pass_rate", pa.float64()),
])
SCHEMA_EXPORT_FILES = pa.schema([
    ("rule_id", pa.int32()), ("file_name", pa.string()), ("file_url", pa.string()), ("row_count", pa.int64()),
    ("exported_at", TS), ("status", pa.string()), ("error_message", pa.string()),
])
SCHEMA_DIM_OU = pa.schema([
    ("org_id", pa.int32()), ("ou_name", pa.string()), ("region", pa.string()), ("country", pa.string()),
])
SCHEMA_EXPORT_LOG = pa.schema([
    ("rule_id", pa.int32()), ("rule_name", pa.string()), ("table_name", pa.string()), ("total_rows", pa.int64()),
    ("exported_at", TS), ("status", pa.string()), ("error_message", pa.string()),
])

def schema_issues():
    fields = [("RUN_ID", pa.string()), ("DQ_RULE_ID", pa.int32()), ("OBJECT_NAME", pa.string()),
              ("LEVEL_NAME", pa.string()), ("DQ_DETECTED_DATE", pa.date32()), ("DQ_ORG_ID", pa.int32())]
    fields += [(c, pa.string()) for c in all_template_columns()]
    return pa.schema(fields)

# ---------------- Helpers ----------------
def now_local():
    return datetime.now(ZoneInfo(TIMEZONE))

def now_utc():
    return datetime.now(timezone.utc)

def clean_columns(df):
    """Spaces / special characters -> '_', upper case:  [Validation Issue] -> VALIDATION_ISSUE"""
    df.columns = [re.sub(r"[^A-Za-z0-9_]+", "_", str(c).strip()).strip("_").upper() for c in df.columns]
    return df

def to_text(s):
    """Column -> text. Whole-number floats lose the '.0' (IDs come back as float when they contain NULLs)."""
    if pd.api.types.is_float_dtype(s):
        return s.map(lambda v: None if pd.isna(v) else (str(int(v)) if float(v).is_integer() else str(v))).astype("string")
    return s.map(lambda v: None if (v is None or (not isinstance(v, str) and pd.isna(v))) else str(v)).astype("string")

def to_arrow(df, schema):
    return pa.Table.from_pandas(df, schema=schema, preserve_index=False)

def storage_options(path):
    if path.startswith("abfss://"):
        return {"bearer_token": notebookutils.credentials.getToken("storage"), "use_fabric_endpoint": "true"}
    return None

def dt(path):                                      # open a Delta table
    return DeltaTable(path, storage_options=storage_options(path))

def is_delta(path):
    return DeltaTable.is_deltatable(path, storage_options=storage_options(path))

def delta_write(path, table, mode, schema_mode=None, partition_by=None):
    """write_deltalake that works on both older (0.x) and newer (1.x) deltalake versions."""
    kwargs = {"mode": mode, "storage_options": storage_options(path)}
    if schema_mode:
        kwargs["schema_mode"] = schema_mode
    if partition_by:
        kwargs["partition_by"] = partition_by
    try:
        write_deltalake(path, table, **kwargs)
    except Exception as e:
        if schema_mode and "rust" in str(e).lower():           # deltalake 0.x: schema_mode needs the rust engine
            write_deltalake(path, table, engine="rust", **kwargs)
        else:
            raise

def delta_delete(path, predicate):
    if is_delta(path):
        dt(path).delete(predicate)

def read_text(path):
    with open(path, encoding="utf-8-sig") as f:                # utf-8-sig: ignores a BOM from Windows editors
        return f.read()

def sql_endpoint():
    return notebookutils.data.connect_to_artifact(LAKEHOUSE, type="Lakehouse")

def run_query(conn, sql):
    """conn.query returns None when the query has no rows -> always return a DataFrame."""
    df = conn.query(sql)
    return df if df is not None else pd.DataFrame()

print(f"DQ config v2 loaded: tables in {TABLES_ROOT}/{DQ_SCHEMA}\nrules in {RULES_ROOT}")
'''),
])

# =====================================================================================================  01 setup
save("01_dq_setup_v2", [
("markdown", r'''
# 01 – DQ Setup v2 (run ONCE, at cut-over)
Recreates the DQ tables whose schema changes in v2, after copying their current contents to
`Files/dq_backup/<timestamp>/`. Creates the new tables and the rule folders.

| Action | Tables |
|---|---|
| **Recreated empty, new schema** (old data backed up) | `dq_rule_catalog`, `dq_run`, `dq_rule_run_log`, `dq_rule_run_log_ou`, `dq_export_files`, `dim_operating_unit` |
| **New** | `dq_issues_current`, `dq_issues_history` |
| **Not touched** | `dq_dimension`, `dim_date`, `dq_ou_region_map` |
| **No longer used** (left in place – drop after the semantic model no longer uses them) | `dq_customer_ou_map`, `dq_failed_records_current`, `dq_failed_records_history` |

Set `CONFIRM_RECREATE = True` to run. After this: re-onboard the rules (`02`), then refresh the semantic model schema.
'''),
("code", r'''
%run 00_dq_config_v2
'''),
("code", r'''
CONFIRM_RECREATE = False     # <- set to True to run the cut-over

RECREATE = {
    T_CATALOG:      SCHEMA_CATALOG,
    T_RUN:          SCHEMA_RUN,
    T_RUN_LOG:      SCHEMA_RUN_LOG,
    T_RUN_LOG_OU:   SCHEMA_RUN_LOG_OU,
    T_EXPORT_FILES: SCHEMA_EXPORT_FILES,
    T_DIM_OU:       SCHEMA_DIM_OU,
}
NEW = {
    T_ISSUES_CURRENT: schema_issues(),
    T_ISSUES_HISTORY: schema_issues(),
}
'''),
("code", r'''
# Step 1: back up and recreate the tables whose schema changes
assert CONFIRM_RECREATE, "Set CONFIRM_RECREATE = True to run the cut-over"

backup_dir = f"{FILES_ROOT}/dq_backup/{now_local():%Y%m%d_%H%M%S}"
os.makedirs(backup_dir, exist_ok=True)

for path, schema in RECREATE.items():
    name = os.path.basename(path)
    local = tmount(path)
    if os.path.exists(local):
        if not os.path.exists(f"{backup_dir}/{name}"):
            shutil.copytree(local, f"{backup_dir}/{name}")
        shutil.rmtree(local)
        print(f"backed up + removed: {name}")
    delta_write(path, schema.empty_table(), mode="overwrite")
    print(f"created: {name}")
'''),
("code", r'''
# Step 2: new tables (issues current / history)
for path, schema in NEW.items():
    name = os.path.basename(path)
    if is_delta(path):
        print(f"exists, left as is: {name}")
        continue
    if path == T_ISSUES_HISTORY:
        delta_write(path, schema.empty_table(), mode="overwrite", partition_by=["DQ_DETECTED_DATE"])
    else:
        delta_write(path, schema.empty_table(), mode="overwrite")
    print(f"created: {name}")
'''),
("code", r'''
# Step 3: rule folders
for d in [RULE_SQL_DIR, POPULATION_DIR, EXPORT_LATEST_DIR, EXPORT_ARCHIVE_DIR]:
    os.makedirs(d, exist_ok=True)
print("folders ready:", RULE_SQL_DIR, POPULATION_DIR, sep="\n  ")
print(f"backup of old tables: {backup_dir}")
'''),
])

# =====================================================================================================  02 onboarding
save("02_dq_rule_onboarding_v2", [
("markdown", r'''
# 02 – DQ Rule Onboarding v2
1. Put the failure query (T-SQL, exactly as written) in `Files/dq_rules/rules/`, e.g. `001_missing_customer_class.sql`
2. Make sure its population query exists in `Files/dq_rules/population/`, e.g. `account.sql`
   – returns **ORG_ID, TOTAL** (one row per OU; ORG_ID may be empty)
3. Add / change the rule below and run the cells: **test** (optional) then **MERGE**.

`rule_id` is the key – never reuse one. To stop a rule set `is_active=False` and MERGE again.
'''),
("code", r'''
%run 00_dq_config_v2
'''),
("code", r'''
# Step 1: rules
rules = [
    dict(
        rule_id=1,
        rule_name="Missing Customer Class 1 or Customer Class 2",
        rule_description="Customer Class 1 and Customer Class 2 must both be populated",
        object_name="Customer Master",
        level_name="CUSTOMER_ACCOUNT",          # free text: label / slicer only
        dimension_name="Completeness",
        sql_file="001_missing_customer_class.sql",
        denominator_sql="account",              # -> population/account.sql
        severity="High",
        business_owner="Customer MDM team",
        is_active=True,
    ),
]
'''),
("code", r'''
# Step 2 (optional): test - files exist, queries run, template columns present, population format
conn = sql_endpoint()

for r in rules:
    print(f"Rule {r['rule_id']}: {r['rule_name']}")
    try:
        df = clean_columns(run_query(conn, read_text(f"{RULE_SQL_DIR}/{r['sql_file']}")))
        filled = [c for c in all_template_columns() if c in df.columns]
        extra  = [c for c in df.columns if c not in all_template_columns() and c != "DQ_DETECTED_DATE"]
        print(f"   failure query OK: {len(df)} rows | template columns filled: {len(filled)}/{len(all_template_columns())}")
        print(f"   extra columns (CSV only): {extra}")

        pop_file = r["denominator_sql"] if r["denominator_sql"].endswith(".sql") else r["denominator_sql"] + ".sql"
        pop = clean_columns(run_query(conn, read_text(f"{POPULATION_DIR}/{pop_file}")))
        if pop.empty:
            print("   population returned no rows -> total = 0 (pass rate will be empty)")
            continue
        assert "TOTAL" in pop.columns, "population query must return a TOTAL column (and ORG_ID)"
        print(f"   population OK: total={int(pd.to_numeric(pop['TOTAL']).sum())}, OUs={len(pop)}")
    except Exception as e:
        print(f"   ERROR: {str(e)[:400]}")
'''),
("code", r'''
# Step 3: MERGE into dq_rule_catalog
src = pd.DataFrame(rules)
ts = now_utc()
src["created_ts"] = ts
src["modified_ts"] = ts
src = to_arrow(src[[f.name for f in SCHEMA_CATALOG]], SCHEMA_CATALOG)

upd = {c: f"s.{c}" for c in SCHEMA_CATALOG.names if c not in ("rule_id", "created_ts")}
(dt(T_CATALOG)
    .merge(src, predicate="t.rule_id = s.rule_id", source_alias="s", target_alias="t")
    .when_matched_update(updates=upd)
    .when_not_matched_insert_all()
    .execute())

dt(T_CATALOG).to_pandas().sort_values("rule_id")
'''),
])

# =====================================================================================================  03 runner
save("03_dq_runner_v2", [
("markdown", r'''
# 03 – DQ Runner v2 (schedule this)
For each active rule in `dq_rule_catalog`:
1. run its `.sql` file **as-is** on the SQL analytics endpoint (T-SQL)
2. clean column names, write **all columns** to its CSV (`latest/` + dated `archive/`)
3. shape the rows to the template (`ISSUE_TEMPLATE`) and add RUN_ID, DQ_RULE_ID, OBJECT_NAME, LEVEL_NAME, DQ_DETECTED_DATE, DQ_ORG_ID
4. failed = rows returned; total = its population query (`ORG_ID, TOTAL`); counts overall and per OU

Writes: `dq_issues_current` (overwrite), `dq_issues_history` (append), `dq_rule_run_log`, `dq_rule_run_log_ou`,
`dq_export_files`, `dim_operating_unit`, `dq_run`. One failing rule does not stop the others.
'''),
("code", r'''
%run 00_dq_config_v2
'''),
("code", r'''
# Step 1: start
run_id     = str(uuid.uuid4())
start_utc  = now_utc()
run_date   = now_local().date()
run_date_s = run_date.isoformat()

if REPLACE_SAME_DAY_RUN:
    for path, col in [(T_RUN_LOG, "run_date"), (T_RUN_LOG_OU, "run_date"), (T_RUN, "run_date"),
                      (T_ISSUES_HISTORY, "DQ_DETECTED_DATE")]:
        delta_delete(path, f"{col} = '{run_date_s}'")

conn  = sql_endpoint()
rules = (dt(T_CATALOG).to_pandas()
            .query("is_active == True")
            .sort_values("rule_id"))

shutil.rmtree(EXPORT_LATEST_DIR, ignore_errors=True)          # files of removed / renamed rules disappear
os.makedirs(EXPORT_LATEST_DIR, exist_ok=True)
archive_dir = f"{EXPORT_ARCHIVE_DIR}/{run_date_s}"
shutil.rmtree(archive_dir, ignore_errors=True)
os.makedirs(archive_dir, exist_ok=True)

print(f"Run {run_id} for {run_date_s}: {len(rules)} active rules")
'''),
("code", r'''
# Step 2: execute rules
issue_cols = all_template_columns()
issue_frames, log_rows, ou_rows, file_rows = [], [], [], []
population_cache = {}            # population file -> DataFrame(ORG_ID, TOTAL), each file runs once per run

def population(name):
    file = name if name.endswith(".sql") else name + ".sql"
    if file not in population_cache:
        pop = clean_columns(run_query(conn, read_text(f"{POPULATION_DIR}/{file}")))
        if "TOTAL" not in pop.columns:                          # population query returned no rows
            pop = pd.DataFrame({"ORG_ID": pd.Series(dtype="float64"), "TOTAL": pd.Series(dtype="int64")})
        pop["ORG_ID"] = (pd.to_numeric(pop["ORG_ID"], errors="coerce") if "ORG_ID" in pop.columns
                         else pd.Series(dtype="float64", index=pop.index))
        pop["ORG_ID"] = pop["ORG_ID"].fillna(UNASSIGNED_ORG).astype("int64")
        pop["TOTAL"] = pd.to_numeric(pop["TOTAL"], errors="coerce").fillna(0).astype("int64")
        population_cache[file] = pop.groupby("ORG_ID", as_index=False)["TOTAL"].sum()
    return population_cache[file]

for r in rules.itertuples(index=False):
    t0 = time.time()
    rule_id   = int(r.rule_id)
    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", r.rule_name).strip("_")[:80]
    file_name = f"{EXPORT_FILE_PREFIX}_{rule_id:03d}_{safe_name}.csv"
    sql_text, sql_hash = None, None
    print(f"Rule {rule_id}: {r.rule_name}")
    try:
        sql_text = read_text(f"{RULE_SQL_DIR}/{r.sql_file}")
        sql_hash = hashlib.sha256(sql_text.encode("utf-8")).hexdigest()[:16]

        # 1. run the failure query as-is, clean column names, everything as text
        df = clean_columns(run_query(conn, sql_text))
        if df.shape[1] == 0:                                    # no rows and no columns: CSV gets the template header
            df = pd.DataFrame(columns=all_template_columns())
        for c in df.columns:
            df[c] = to_text(df[c])
        if "DQ_DETECTED_DATE" in df.columns:
            df["DQ_DETECTED_DATE"] = run_date_s

        # 2. full CSV (all columns)
        df.to_csv(f"{EXPORT_LATEST_DIR}/{file_name}", index=False, encoding="utf-8-sig")
        shutil.copyfile(f"{EXPORT_LATEST_DIR}/{file_name}", f"{archive_dir}/{file_name}")
        file_rows.append(dict(rule_id=rule_id, file_name=file_name, file_url=f"{SHAREPOINT_FOLDER_URL.rstrip('/')}/{file_name}",
                              row_count=len(df), exported_at=now_utc(), status="SUCCESS", error_message=None))

        # 3. template: exists -> taken, missing -> blank, extra -> dropped
        tmpl = all_template_columns()
        issues = pd.DataFrame({c: (df[c] if c in df.columns else pd.Series([None] * len(df), dtype="string"))
                               for c in tmpl}, index=df.index)
        org = pd.to_numeric(issues["ORG_ID"], errors="coerce") if "ORG_ID" in issues.columns \
              else pd.Series([None] * len(df), dtype="float64")
        issues["RUN_ID"]           = run_id
        issues["DQ_RULE_ID"]       = rule_id
        issues["OBJECT_NAME"]      = r.object_name
        issues["LEVEL_NAME"]       = r.level_name
        issues["DQ_DETECTED_DATE"] = run_date
        issues["DQ_ORG_ID"]        = org.fillna(UNASSIGNED_ORG).astype("int64").values
        issue_frames.append(issues)

        # 4. counts: overall + per OU
        pop    = population(r.denominator_sql)
        failed = issues.groupby("DQ_ORG_ID").size()
        total  = int(pop["TOTAL"].sum())
        n_fail = len(issues)
        log_rows.append(dict(run_id=run_id, run_date=run_date, run_ts=start_utc, rule_id=rule_id, sql_file=r.sql_file,
                             sql_hash=sql_hash, denominator_sql=r.denominator_sql, total_count=total,
                             failed_count=n_fail, passed_count=total - n_fail,
                             pass_rate=round((total - n_fail) / total, 6) if total > 0 else None,
                             status="SUCCESS", error_message=None, duration_sec=round(time.time() - t0, 1)))
        pop_ou = dict(zip(pop["ORG_ID"], pop["TOTAL"]))
        for ou in sorted(set(pop_ou) | set(failed.index)):
            t_ou, f_ou = int(pop_ou.get(ou, 0)), int(failed.get(ou, 0))
            ou_rows.append(dict(run_id=run_id, run_date=run_date, run_ts=start_utc, rule_id=rule_id, org_id=int(ou),
                                total_count=t_ou, failed_count=f_ou, passed_count=t_ou - f_ou,
                                pass_rate=round((t_ou - f_ou) / t_ou, 6) if t_ou > 0 else None))
        print(f"   failed={n_fail}  total={total}  OUs={len(set(pop_ou) | set(failed.index))}")

    except Exception as e:
        err = str(e)[:2000]
        log_rows.append(dict(run_id=run_id, run_date=run_date, run_ts=start_utc, rule_id=rule_id, sql_file=r.sql_file,
                             sql_hash=sql_hash, denominator_sql=r.denominator_sql, total_count=None, failed_count=None,
                             passed_count=None, pass_rate=None, status="FAILED", error_message=err,
                             duration_sec=round(time.time() - t0, 1)))
        file_rows.append(dict(rule_id=rule_id, file_name=file_name, file_url=None, row_count=None,
                              exported_at=now_utc(), status="FAILED", error_message=err))
        print(f"   FAILED: {err[:300]}")
'''),
("code", r'''
# Step 3: issues -> current (overwrite) + history (append)
issues_schema = schema_issues()
if issue_frames:
    all_issues = pd.concat(issue_frames, ignore_index=True)
else:
    all_issues = pd.DataFrame(columns=issues_schema.names)
for c in issue_cols:
    if c not in all_issues.columns:
        all_issues[c] = pd.Series([None] * len(all_issues), dtype="string")
all_issues = all_issues[issues_schema.names]
issues_tbl = to_arrow(all_issues, issues_schema)

delta_write(T_ISSUES_CURRENT, issues_tbl, mode="overwrite", schema_mode="overwrite")
delta_write(T_ISSUES_HISTORY, issues_tbl, mode="append", schema_mode="merge", partition_by=["DQ_DETECTED_DATE"])
print(f"issues written: {len(all_issues)}")
'''),
("code", r'''
# Step 4: run logs + export file links
if log_rows:
    delta_write(T_RUN_LOG, to_arrow(pd.DataFrame(log_rows), SCHEMA_RUN_LOG), mode="append")
if ou_rows:
    delta_write(T_RUN_LOG_OU, to_arrow(pd.DataFrame(ou_rows), SCHEMA_RUN_LOG_OU), mode="append")
if file_rows:
    delta_write(T_EXPORT_FILES, to_arrow(pd.DataFrame(file_rows), SCHEMA_EXPORT_FILES), mode="overwrite")
'''),
("code", r'''
# Step 5: OU dimension = OU names + every org_id seen in this run + Unassigned (-1), with region / country
try:
    ou = clean_columns(run_query(conn, OU_SOURCE_SQL))
    ou = pd.DataFrame({"org_id": pd.to_numeric(ou["ORG_ID"], errors="coerce"), "ou_name": ou["OU_NAME"].astype("string")})
    ou = ou.dropna(subset=["org_id"])
except Exception as e:
    print(f"OU source not available, using org_id as name: {str(e)[:200]}")
    ou = pd.DataFrame({"org_id": pd.Series(dtype="float64"), "ou_name": pd.Series(dtype="string")})

seen = set(int(x) for x in all_issues["DQ_ORG_ID"].unique()) | set(int(x) for p in population_cache.values() for x in p["ORG_ID"])
ou["org_id"] = ou["org_id"].astype("int64")
extra = sorted(seen - set(ou["org_id"]) - {UNASSIGNED_ORG})
ou = pd.concat([ou,
                pd.DataFrame({"org_id": extra, "ou_name": [str(x) for x in extra]}),
                pd.DataFrame({"org_id": [UNASSIGNED_ORG], "ou_name": ["Unassigned"]})], ignore_index=True)
ou = ou.drop_duplicates("org_id")

try:
    reg = clean_columns(run_query(conn, OU_REGION_SQL))
    reg = pd.DataFrame({"org_id": pd.to_numeric(reg["ORG_ID"], errors="coerce"),
                        "region": reg["REGION"].astype("string"), "country": reg["COUNTRY"].astype("string")}) \
            .dropna(subset=["org_id"]).drop_duplicates("org_id")
    reg["org_id"] = reg["org_id"].astype("int64")
    ou = ou.merge(reg, on="org_id", how="left")
except Exception as e:
    print(f"Region map not available: {str(e)[:200]}")
    ou["region"], ou["country"] = None, None
ou["region"]  = ou["region"].fillna("Unmapped").astype("string")
ou["country"] = ou["country"].fillna("Unmapped").astype("string")

delta_write(T_DIM_OU, to_arrow(ou[["org_id", "ou_name", "region", "country"]], SCHEMA_DIM_OU), mode="overwrite")
'''),
("code", r'''
# Step 6: retention (history table + CSV archive folders)
cutoff = run_date - timedelta(days=HISTORY_RETENTION_DAYS)
delta_delete(T_ISSUES_HISTORY, f"DQ_DETECTED_DATE < '{cutoff.isoformat()}'")
for d in os.listdir(EXPORT_ARCHIVE_DIR):
    try:
        if datetime.strptime(d, "%Y-%m-%d").date() < cutoff:
            shutil.rmtree(f"{EXPORT_ARCHIVE_DIR}/{d}", ignore_errors=True)
    except ValueError:
        pass
'''),
("code", r'''
# Step 7: close the run
n_exec  = len(log_rows)
n_error = sum(1 for x in log_rows if x["status"] == "FAILED")
status  = "SUCCESS" if n_error == 0 else ("FAILED" if n_error == n_exec else "PARTIAL")

delta_write(T_RUN, to_arrow(pd.DataFrame([dict(run_id=run_id, run_date=run_date, start_ts=start_utc, end_ts=now_utc(),
                                               status=status, rules_executed=n_exec, rules_errored=n_error)]),
                            SCHEMA_RUN), mode="append")

print(f"Run {run_id} finished: {status} ({n_exec} rules, {n_error} errored)")
display(pd.DataFrame(log_rows)[["rule_id", "status", "total_count", "failed_count", "pass_rate", "duration_sec", "error_message"]])
'''),
("code", r'''
# Step 8: return status to the pipeline
notebookutils.notebook.exit(status)
'''),
])

# =====================================================================================================  04 export tables
save("04_dq_export_tables_v2", [
("markdown", r'''
# 04 – DQ Export Tables v2
Loads every rule's CSV from the **latest** run (`Files/dq_exports/latest/`) into its own table in schema `Exports`:
`Exports.dq_rule_<id>` – all columns of the rule's query (failures), plus `dq_rule_id`, `dq_exported_at`.
Overwritten on every run. Summary per rule: `Exports.export_table_log`.

Run in the pipeline **after** `03_dq_runner_v2`. It reads the CSVs, so the queries are not executed again.
'''),
("code", r'''
%run 00_dq_config_v2
'''),
("code", r'''
files   = dt(T_EXPORT_FILES).to_pandas()
catalog = dt(T_CATALOG).to_pandas()[["rule_id", "rule_name"]]
files   = files.merge(catalog, on="rule_id", how="left").query("status == 'SUCCESS'").sort_values("rule_id")
exported_at = now_utc()
log = []

for f in files.itertuples(index=False):
    table = f"dq_rule_{int(f.rule_id):03d}"
    try:
        df = pd.read_csv(f"{EXPORT_LATEST_DIR}/{f.file_name}", dtype=str, keep_default_na=False, na_values=[""],
                         encoding="utf-8-sig")
        df = clean_columns(df)
        df = df.loc[:, ~pd.Index(df.columns).duplicated()]          # duplicate names after cleaning: keep first
        for c in df.columns:
            df[c] = df[c].astype("string")
        df["DQ_RULE_ID"] = int(f.rule_id)
        df["DQ_EXPORTED_AT"] = exported_at
        schema = pa.schema([(c, pa.string()) for c in df.columns if c not in ("DQ_RULE_ID", "DQ_EXPORTED_AT")]
                           + [("DQ_RULE_ID", pa.int32()), ("DQ_EXPORTED_AT", TS)])
        delta_write(tpath(table, EXPORTS_SCHEMA), to_arrow(df[schema.names], schema), mode="overwrite", schema_mode="overwrite")
        log.append(dict(rule_id=int(f.rule_id), rule_name=f.rule_name, table_name=f"{EXPORTS_SCHEMA}.{table}",
                        total_rows=len(df), exported_at=exported_at, status="SUCCESS", error_message=None))
        print(f"{EXPORTS_SCHEMA}.{table}: {len(df)} rows")
    except Exception as e:
        log.append(dict(rule_id=int(f.rule_id), rule_name=f.rule_name, table_name=f"{EXPORTS_SCHEMA}.{table}",
                        total_rows=None, exported_at=exported_at, status="FAILED", error_message=str(e)[:2000]))
        print(f"{table} FAILED: {str(e)[:300]}")

if log:
    delta_write(T_EXPORT_LOG, to_arrow(pd.DataFrame(log), SCHEMA_EXPORT_LOG), mode="overwrite", schema_mode="overwrite")
n_err = sum(1 for x in log if x["status"] == "FAILED")
notebookutils.notebook.exit(f"tables={len(log) - n_err}; errors={n_err}")
'''),
])


# =====================================================================================================  05 onboarding from CSV
save("05_dq_rule_onboarding_csv_v2", [
("markdown", r"""
# 05 – DQ Rule Onboarding from CSV
Reads `Files/dq_rules/rule_catalog.csv` (maintained by the functional team), checks every row and MERGEs the valid
rows into `dq_rule_catalog` – the same table and the same MERGE as `02_dq_rule_onboarding_v2`.

- Invalid rows are **skipped** (the others still load) and listed in `Files/dq_rules/rule_catalog_errors.csv`,
  so the functional team sees what to fix without opening a notebook.
- Rules not in the CSV are left untouched. To stop a rule, set `is_active` to `false`.
- If the same `rule_id` is also maintained with `02`, the one that runs last wins.

Run it as the **first activity** of the daily pipeline (so CSV changes apply to that run), or on its own.
"""),
("code", r"""
%run 00_dq_config_v2
"""),
("code", r"""
# Step 1: read the CSV (comma or semicolon - Excel in European locales saves with ';')
CATALOG_CSV = f"{RULES_ROOT}/rule_catalog.csv"
ERRORS_CSV  = f"{RULES_ROOT}/rule_catalog_errors.csv"

REQUIRED = ["rule_id", "rule_name", "rule_description", "object_name", "level_name", "dimension_name",
            "sql_file", "denominator_sql", "severity", "business_owner", "is_active"]

csv = pd.read_csv(CATALOG_CSV, sep=None, engine="python", dtype=str, keep_default_na=False, encoding="utf-8-sig")
csv.columns = [c.strip().lower() for c in csv.columns]
csv = csv.apply(lambda col: col.str.strip())
csv = csv[(csv != "").any(axis=1)]                       # ignore empty lines
missing_cols = [c for c in REQUIRED if c not in csv.columns]
assert not missing_cols, f"rule_catalog.csv is missing columns: {missing_cols}"
print(f"{len(csv)} rows in {CATALOG_CSV}")
"""),
("code", r"""
# Step 2: check each row
TRUE, FALSE = {"true", "yes", "y", "1"}, {"false", "no", "n", "0"}
dup_ids = set(csv["rule_id"][csv["rule_id"].duplicated(keep=False)])
valid, errors = [], []

for i, row in csv.iterrows():
    problems = []
    if not row["rule_id"].isdigit():
        problems.append("rule_id must be a whole number")
    elif row["rule_id"] in dup_ids:
        problems.append("rule_id appears more than once")
    for c in ["rule_name", "sql_file", "denominator_sql"]:
        if not row[c]:
            problems.append(f"{c} is empty")
    if row["sql_file"] and not os.path.isfile(f"{RULE_SQL_DIR}/{row['sql_file']}"):
        problems.append(f"sql_file not found in Files/dq_rules/rules/")
    pop_file = row["denominator_sql"] if row["denominator_sql"].endswith(".sql") else row["denominator_sql"] + ".sql"
    if row["denominator_sql"] and not os.path.isfile(f"{POPULATION_DIR}/{pop_file}"):
        problems.append(f"population file {pop_file} not found in Files/dq_rules/population/")
    if row["is_active"].lower() not in TRUE | FALSE:
        problems.append("is_active must be true or false")

    if problems:
        errors.append(dict(csv_line=i + 2, rule_id=row["rule_id"], rule_name=row["rule_name"], problems="; ".join(problems)))
    else:
        r = {c: (row[c] or None) for c in REQUIRED}
        r["rule_id"] = int(row["rule_id"])
        r["is_active"] = row["is_active"].lower() in TRUE
        valid.append(r)

pd.DataFrame(errors, columns=["csv_line", "rule_id", "rule_name", "problems"]) \
  .to_csv(ERRORS_CSV, index=False, encoding="utf-8-sig")
print(f"valid: {len(valid)}   skipped: {len(errors)}   (details: {ERRORS_CSV})")
if errors:
    display(pd.DataFrame(errors))
"""),
("code", r"""
# Step 3: MERGE the valid rows into dq_rule_catalog (same logic as 02)
if valid:
    src = pd.DataFrame(valid)
    ts = now_utc()
    src["created_ts"] = ts
    src["modified_ts"] = ts
    src = to_arrow(src[[f.name for f in SCHEMA_CATALOG]], SCHEMA_CATALOG)

    upd = {c: f"s.{c}" for c in SCHEMA_CATALOG.names if c not in ("rule_id", "created_ts")}
    (dt(T_CATALOG)
        .merge(src, predicate="t.rule_id = s.rule_id", source_alias="s", target_alias="t")
        .when_matched_update(updates=upd)
        .when_not_matched_insert_all()
        .execute())
    print(f"merged {len(valid)} rule(s) into dq_rule_catalog")

notebookutils.notebook.exit(f"merged={len(valid)}; skipped={len(errors)}")
"""),
])

print(sorted(os.listdir(OUT)))
