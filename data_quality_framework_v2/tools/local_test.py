import json, sqlite3, os, shutil, types, pandas as pd
ROOT="/tmp/lh"; shutil.rmtree(ROOT, ignore_errors=True)
def cells(nb):
    return ["".join(c["source"]) for c in json.load(open(f"/home/claude/v2/notebooks/{nb}.ipynb"))["cells"]
            if c["cell_type"]=="code" and not "".join(c["source"]).startswith("%run")]
# ---- fake SQL endpoint (sqlite) ----
db=sqlite3.connect(":memory:")
db.executescript("""
CREATE TABLE incorta_source_tables__hr_operating_units(ORGANIZATION_ID INT, OU_NAME TEXT);
INSERT INTO incorta_source_tables__hr_operating_units VALUES (81,'IT_RHIAG_IA'),(82,'CZ_LKQ_SRO');
CREATE TABLE acct(CUST_ACCOUNT_ID INT, ACCOUNT_NUMBER TEXT, CLASS1 TEXT);
INSERT INTO acct VALUES (1,'A100',NULL),(2,'A200','X'),(3,'A300',NULL),(4,'A400','Y');
CREATE TABLE site(SITE_ID INT, CUST_ACCOUNT_ID INT, ORG_ID INT, POSTAL TEXT);
INSERT INTO site VALUES (11,1,81,NULL),(12,1,82,'123'),(13,2,81,NULL),(14,3,NULL,NULL);
""")
class Conn:
    def query(self, sql):
        if "dq_ou_region_map" in sql: raise Exception("Invalid object name dq.dq_ou_region_map")
        return pd.read_sql_query(sql, db)
nu=types.SimpleNamespace(data=types.SimpleNamespace(connect_to_artifact=lambda *a,**k: Conn()),
                         notebook=types.SimpleNamespace(exit=lambda v: print("EXIT:", v)),
                         runtime=types.SimpleNamespace(context={"currentWorkspaceId":"ws-guid"}),
                         lakehouse=types.SimpleNamespace(get=lambda n: {"id":"lh-guid"}),
                         credentials=types.SimpleNamespace(getToken=lambda a: "tok"))
g={"notebookutils":nu, "display":lambda x: print(x.to_string() if hasattr(x,"to_string") else x)}
cfg=cells("00_dq_config_v2")[0].replace('LH_ROOT     = "/lakehouse/default"', f'LH_ROOT = "{ROOT}"')
cfg=cfg.replace('TABLES_ROOT = f"abfss://{WORKSPACE_ID}@onelake.dfs.fabric.microsoft.com/{LAKEHOUSE_ID}/Tables"', 'TABLES_ROOT = TABLES_MOUNT')
cfg=cfg.replace('CUSTOMER_SITE     = CUSTOMER_ACCOUNT + []', 'CUSTOMER_SITE = CUSTOMER_ACCOUNT + ["CUST_ACCT_SITE_ID", "POSTAL_CODE"]')
exec(cfg,g)
# pretend an old v1 table exists (to test backup)
os.makedirs(g["T_RUN_LOG"]); open(g["T_RUN_LOG"]+"/old.txt","w").write("v1")
s=cells("01_dq_setup_v2"); exec(s[0].replace("CONFIRM_RECREATE = False","CONFIRM_RECREATE = True"),g); [exec(x,g) for x in s[1:]]
# rule + population files (Customer class = account level, one row per account; site rule with ORG_ID; a broken rule)
open(g["RULE_SQL_DIR"]+"/001_missing_class.sql","w").write(
 "SELECT ACCOUNT_NUMBER, CUST_ACCOUNT_ID, NULL AS ORG_ID, 'Missing class' AS [Validation Issue], 'CLASS1' AS DQ_FIELD, 'x' AS EXTRA_COL, '2020-01-01' AS DQ_DETECTED_DATE FROM acct WHERE CLASS1 IS NULL")
open(g["RULE_SQL_DIR"]+"/002_site_postal.sql","w").write(
 "SELECT a.ACCOUNT_NUMBER, s.SITE_ID AS CUST_ACCT_SITE_ID, s.ORG_ID, 'POSTAL' AS DQ_FIELD FROM site s JOIN acct a ON a.CUST_ACCOUNT_ID=s.CUST_ACCOUNT_ID WHERE s.POSTAL IS NULL")
open(g["RULE_SQL_DIR"]+"/003_broken.sql","w").write("SELECT * FROM no_such_table")
open(g["POPULATION_DIR"]+"/account.sql","w").write("SELECT NULL AS ORG_ID, COUNT(*) AS TOTAL FROM acct")
open(g["POPULATION_DIR"]+"/site.sql","w").write("SELECT ORG_ID, COUNT(*) AS TOTAL FROM site GROUP BY ORG_ID")
o=cells("02_dq_rule_onboarding_v2"); exec(o[0],g)
g["rules"]=[dict(g["rules"][0], sql_file="001_missing_class.sql"),
  dict(rule_id=2, rule_name="Site missing postal code", rule_description="d", object_name="Customer Master", level_name="CUSTOMER_SITE",
       dimension_name="Completeness", sql_file="002_site_postal.sql", denominator_sql="site", severity="Low", business_owner="x", is_active=True),
  dict(rule_id=3, rule_name="Broken rule", rule_description="d", object_name="Customer Master", level_name="CUSTOMER_ACCOUNT",
       dimension_name="Validity", sql_file="003_broken.sql", denominator_sql="account", severity="Low", business_owner="x", is_active=True)]
exec(o[1],g); print(exec(o[2],g) or "merged")
for run in (1,2):
    print(f"\n######## RUNNER run {run}")
    for x in cells("03_dq_runner_v2"): exec(x,g)
from deltalake import DeltaTable as DT
pd.set_option("display.width",250); pd.set_option("display.max_columns",30)
print("\n=== run_log"); print(DT(g["T_RUN_LOG"]).to_pandas()[["rule_id","status","total_count","failed_count","pass_rate","sql_hash"]])
print("=== run_log_ou"); print(DT(g["T_RUN_LOG_OU"]).to_pandas().sort_values(["rule_id","org_id"])[["rule_id","org_id","total_count","failed_count","pass_rate"]])
print("=== issues_current"); print(DT(g["T_ISSUES_CURRENT"]).to_pandas()[["DQ_RULE_ID","LEVEL_NAME","DQ_DETECTED_DATE","DQ_ORG_ID","ACCOUNT_NUMBER","CUST_ACCT_SITE_ID","ORG_ID","VALIDATION_ISSUE","DQ_FIELD"]])
print("=== issues_history rows:", len(DT(g["T_ISSUES_HISTORY"]).to_pandas()), "| dq_run rows:", len(DT(g["T_RUN"]).to_pandas()))
print("=== dim_ou"); print(DT(g["T_DIM_OU"]).to_pandas())
print("=== export_files"); print(DT(g["T_EXPORT_FILES"]).to_pandas()[["rule_id","file_name","row_count","status"]])
print("=== CSV 001:"); print(open(g["EXPORT_LATEST_DIR"]+"/DQ_Rule_001_Missing_Customer_Class_1_or_Customer_Class_2.csv").read())
print("\n######## EXPORT TABLES")
for x in cells("04_dq_export_tables_v2"): exec(x,g)
print(DT(g["tpath"]("dq_rule_001","Exports")).to_pandas())
print("backup dir:", os.listdir(g["FILES_ROOT"]+"/dq_backup"))
print("\n######## ADD TEMPLATE COLUMN + RUN AGAIN")
g["CUSTOMER_ACCOUNT"].append("NEW_TEST_COL"); g["TEMPLATE_COLUMNS"]["CUSTOMER_ACCOUNT"]=g["CUSTOMER_ACCOUNT"]
for x in cells("03_dq_runner_v2"): exec(x,g)
cur=DT(g["T_ISSUES_CURRENT"]).to_pandas(); his=DT(g["T_ISSUES_HISTORY"]).to_pandas()
print("current has NEW_TEST_COL:", "NEW_TEST_COL" in cur.columns, "| history has NEW_TEST_COL:", "NEW_TEST_COL" in his.columns, "| history rows:", len(his))
