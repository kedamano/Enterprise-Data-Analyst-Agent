# Live Data Source Probe

- Time: 2026-12-27 04:53:43
- Summary: **3 PASS / 0 SKIP / 0 FAIL**

| Source | Dialect | Target | Status | Detail |
|---|---|---|---|---|
| mysql_live | mysql | `mysql+pymysql://root:@127.0.0.1:3307/da_agent` | PASS | SELECT 1 成功: 8.0.26 |
| duckdb_live | duckdb | `data/_live_probe.duckdb` | PASS | SELECT 1 -> (1,) |
| excel_live | excel | `data/_live_probe.xlsx` | PASS | sheets=['sales'] |
