# ALMA-04 P0/P1/P2 收口：安全、持久化、适配器、调度、沙箱、报告与协作

日期：2026-12-26

## P0

### 1. SQLite 持久化（JSON → SQLite）

- 新增 `app/core/alma/sqlite_store.py`：命名空间文档存储，WAL + 事务 + 线程锁。
- 首次打开自动导入旧 JSON / JSONL 并重命名为 `*.bak`，不丢历史数据。
- 已迁移：Board / Lead / Review / Swarm / Plugin / Team / Semantic Governance / Quality / Insights / Reports / Rearview。
- 默认统一落 `data/alma.db`，测试可传独立路径。

### 2. 全量 RBAC / 租户隔离 / 审计

- `app/core/alma/rbac.py` 新增 `require_editor` / `require_admin` / `scope_tenant`。
- 所有 Alma 新 API 接入 `Depends(current_principal)`：读接口按租户过滤，写接口要求 editor+，危险操作要求 admin/owner。
- 租户字段覆盖 Board / Lead / Swarm / Review / Plugin / Team / Semantic / Quality / Insight / Report / Rearview。
- 所有写操作调用 `audit_action` 写入统一审计；`PermissionError` 统一返回 403。

### 3. 真实数据源执行适配器

- 新增 `app/core/tools/adapters.py`：DuckDB（duckdb 驱动）、Excel（openpyxl → 内存 SQLite）、ClickHouse（HTTP JSON）。
- `sql_tool` 与 `schema_tool` 自动路由；返回结构与 SQLAlchemy 路径一致。
- `datasource.py` 识别 duckdb / excel / clickhouse DSN。

### 4. 主动洞察调度与通知

- 新增 `app/core/insights/notifications.py`：in-app / webhook / SMTP 三通道，失败记录不阻塞。
- 新增 `app/core/insights/scheduler.py`：后台线程周期扫描，支持 API 启停、立即运行、状态查询。
- 新增 `/api/v1/insights/scheduler/*`、`/api/v1/insights/notifications`。
- `INSIGHTS_SCHEDULER_ENABLED=true` 时随应用生命周期启动/停止。

### 5. 质量闭环接评测 Runner

- `QualityStore.run_eval_regression` 调用 `app.eval.runner.evaluate`，按 pass_rate + gates 判定。
- 新增 `/api/v1/quality/regression/eval`、`/api/v1/quality/eval-set/export`。

## P1

### 6. 语义治理闭环

- 指标版本历史、自动版本号、回滚、SQL AST 校验、上下游影响面。
- 新增 `/metrics/{metric}/validate|history|rollback|impact`。
- 前端治理中心新增「校验/历史」详情面板与语义包导入/导出。

### 7. 插件沙箱

- 新增 `app/core/plugins/sandbox.py` + `_sandbox_runner.py`：子进程 `python -I` 隔离执行。
- 审计钩子拦截网络、子进程、ctypes、敏感路径与沙箱外写入；超时与输出上限保护。
- 仅签名本地插件可执行 `file:*.py` 入口；未签名插件仍只返回 manifest 声明。

### 8. 报告增强

- 报告版本保存/列表/统一 diff；HTML 自包含导出；CSV 数据导出；PPTX 多页（每页 12 行）。
- 新增 `/api/v1/reports/versions*`、`/export/html`、`/export/csv`。
- `ShareBar` 新增 HTML 导出与「存版本」。

### 9. OpenTelemetry 接入

- `app/core/alma/observability.py` 的 span 完成时调用 `otel_trace.emit_span`，带 trace/span id、状态、耗时与错误。
- `/api/v1/perf/observability` 返回 `otel_enabled`。

## P2

### 10. 多用户协作

- Team Workspace 新增活动流、提交评论、负责人分配、在线心跳/在线状态。
- 新增 `/api/v1/team/workspaces/{id}/stream` SSE、`/activity`、`/comments`、`/assign`、`/heartbeat`。
- `TeamView` 接入 SSE 实时刷新、协作动态、评论与分配。

### 11. 方法参考文件补齐

- 补齐 12 个方法参考文件（指标口径、拆解归因、统计严谨、图表选择、可视化工程、决策简报、常见陷阱、财务、FP&A、销售管道、实验设计、同期群留存）。
- 修复 `tests/test_catalog_disclosure.py` 11 个既有失败；真实嵌入模型测试在安装 `sentence-transformers` 后通过。

## 验证

- 新增 `tests/test_alma_p0_p1_p2.py`：**12 passed**。
- 后端定向 + 既有相关：**358 passed**（Alma / auth / catalog / datasource / export / feedback / review / semantic / skills / team / sql / schema / profile / report / pdf）。
- 前端全量：**33 files / 197 tests passed**。
- E2E：`web/e2e/alma.spec.ts` **9 passed**。
- `cd web && npm run build` 通过（主包约 717KB，视图独立 chunk）。
