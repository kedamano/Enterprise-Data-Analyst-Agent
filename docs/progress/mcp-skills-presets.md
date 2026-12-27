# MCP 与 Skills 预置（2026-12-27）

本轮从 GitHub 选取适合企业数据分析场景的 MCP server 与 Agent Skills，按项目现有
`MCPServerStore` / `SkillStore` 约定预置，并用真实 stdio 握手 + 工具调用验证。

## MCP 预置（`data/mcp_servers.json`）

| id | 上游 | 版本 | 工具数 | 默认 | 说明 |
|---|---|---|---:|---|---|
| `dbhub-sqlite` | [bytebase/dbhub](https://github.com/bytebase/dbhub) | `@bytebase/dbhub@2.7.2` | 2 | 启用·只读 | `execute_sql` / `search_objects`；`config/mcp/dbhub.toml` 强制 `readonly = true`，默认指向 `data/sample_enterprise.db`；改 DSN 可切 MySQL/PostgreSQL/DuckDB 等 |
| `duckdb-motherduck` | [motherduckdb/mcp-server-motherduck](https://github.com/motherduckdb/mcp-server-motherduck) | `1.1.1` | 4 | 启用·只读 | `execute_query` / `list_databases` / `list_tables` / `list_columns`；默认指向 `data/sample_analytics.duckdb` |
| `excel-mcp-readonly` | [haris-musa/excel-mcp-server](https://github.com/haris-musa/excel-mcp-server) | `2.6.1` | 8 | 启用·只读 | `describe_workbook` / `read_range` / `find_cells` 等；`--read-only --allow-dir data` |
| `fetch` | [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) | `mcp-server-fetch==2026.12.25` | 1 | 停用 | 官方只读网页抓取；会访问外网/内网 URL，确认网络边界后启用 |
| `chart-antv` | [antvis/mcp-server-chart](https://github.com/antvis/mcp-server-chart) | `0.9.10` | 27 | 停用 | 默认调用 AntV 公网渲染服务，有数据出境风险；自建 `VIS_REQUEST_SERVER` 后再启用 |

安全默认：只有本地只读数据面默认启用；所有预置 server 均 `read_only: true`，
`fetch` / `chart-antv` 默认停用。DBHub 的只读由 TOML 的 `readonly = true` 强制，
DuckDB 由 `mcp-server-motherduck` 默认只读模式强制，Excel 由 `--read-only` 强制。

### 真实握手与调用证据

- `build_mcp_tools_report()`：**14 个命名空间工具绑定，skipped=[]**。
- `mcp__dbhub-sqlite__execute_sql`：`SELECT COUNT(*) AS n FROM fact_sales` → `3120`；
  `DELETE FROM fact_sales` → `READONLY_VIOLATION`（被拒）。
- `mcp__duckdb-motherduck__execute_query`：`SELECT region, revenue FROM sales ...` → 3 行；
  `DELETE FROM sales` → `attached in read-only mode`（被拒）。
- `mcp__excel-mcp-readonly__list_workbooks` → `sample_sales.xlsx`；
  `describe_workbook` → sheet `sales` / `A1:C4`；`read_range` → 表头 + 3 行。
- `fetch` / `chart-antv` 也分别 probe 成功（1 / 27 工具），但默认停用。

### 修复的接入层缺陷

预置真实 server 时发现 `mcp_client/client.py::_tool_views` 只读 `inputSchema`，
而 mcp 2.x 的 `Tool` 字段是 `input_schema`，导致所有外部工具 schema 变成 `{}`、
Agent 无法知道入参。已兼容 `input_schema` / `inputSchema` / dict 三种形态，并加回归测试。

## Skills 预置（`data/skills/`）

从 GitHub 复制完整技能目录（保留 `SKILL.md`、脚本/参考文件与 LICENSE），共新增 8 个：

| 本地 id | 上游 | 许可 |
|---|---|---|
| `xlsx` / `pdf` / `docx` / `pptx` | [anthropics/skills](https://github.com/anthropics/skills) @ `719bc4d` | Apache-2.0 |
| `data-science` / `database-expert` / `data-engineering` / `statistics-verifier` | [travisjneuman/.claude](https://github.com/travisjneuman/.claude) @ `2b04431` | MIT |

加上项目自建 5 个技能，`SkillStore` 共 **13 个技能**，`catalog` 的 skill 条目为 13；
`render_skills_for_prompt` 可正常注入 `xlsx` / `statistics-verifier` 等正文。
来源与许可见 `data/skills/ATTRIBUTION.md`。

## 复跑 / 重新预置

```bash
python scripts/seed_mcp_and_skills.py
```

脚本幂等：已存在的 server id / 技能 id 跳过；会生成
`data/sample_analytics.duckdb`（用 mcp-server-motherduck 同款 duckdb 1.5.6 生成，
避免本机 duckdb 2.x storage v69 与 server 不兼容）与 `data/sample_sales.xlsx`。

## 测试

- 新增 `tests/test_mcp_presets.py`：预置配置合法性 / 只读标记 / DBHub TOML /
  技能存在与来源 / `_tool_views` schema 兼容。
- `tests/conftest.py` 增加 `MCP_SERVERS_PATH` 临时隔离，普通测试不会真的拉起
  npx/uvx 子进程；需要测 MCP 的用例自行 monkeypatch。
- 相关回归：`test_mcp_presets.py` + MCP/Skills 相关 7 个文件 **125 passed**（非 quarantine）；全量阻塞门 **2254 passed, 26 skipped, 289 deselected, 0 failed, 0 errors**（559.43s，`EXIT:0`）。
