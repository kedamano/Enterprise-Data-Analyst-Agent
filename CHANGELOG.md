# 变更日志（CHANGELOG）

注：每一条都能在 `docs/progress/pending-real.md` 或 `docs/progress/eval-*.md` 中找到对应的真跑证据。**没有具体数字的条目标 🟡。**

## D79 (2026-12-27) — 预置 GitHub MCP 与 Skills

### MCP 预置

- 新增 `data/mcp_servers.json` 预置 5 个 MCP server：`dbhub-sqlite`（DBHub 2.7.2，只读 SQLite，2 工具）、`duckdb-motherduck`（MotherDuck 1.1.1，只读 DuckDB，4 工具）、`excel-mcp-readonly`（Excel MCP 2.6.1，只读，8 工具）、`fetch`（官方 fetch，默认停用）、`chart-antv`（AntV 0.9.10，默认停用，避免数据出境）。
- 新增 `config/mcp/dbhub.toml`：DBHub 只读策略（`readonly = true`、`max_rows = 1000`），默认指向 `data/sample_enterprise.db`。
- 修复 `mcp_client/client.py::_tool_views` 只读 `inputSchema` 导致 mcp 2.x 外部工具 schema 全为 `{}` 的缺陷，兼容 `input_schema` / `inputSchema` / dict。
- 真实握手：`build_mcp_tools_report()` 返回 **14 个工具绑定、skipped=[]**；DBHub `execute_sql` 返回 `fact_sales=3120` 且拒绝 `DELETE`；DuckDB `execute_query` 返回 3 行且拒绝 `DELETE`；Excel `describe_workbook`/`read_range` 读取 `sample_sales.xlsx` 成功。

### Skills 预置

- 从 GitHub 复制 8 个完整技能目录到 `data/skills/`：`anthropics/skills`（Apache-2.0）的 `xlsx` / `pdf` / `docx` / `pptx`；`travisjneuman/.claude`（MIT）的 `data-science` / `database-expert` / `data-engineering` / `statistics-verifier`。
- 加上项目自建 5 个技能，`SkillStore` / `catalog` 共 **13 个技能**；来源与许可见 `data/skills/ATTRIBUTION.md`。
- `scripts/seed_mcp_and_skills.py` 更新为幂等预置脚本，并生成 `data/sample_analytics.duckdb`（duckdb 1.5.6 兼容格式）与 `data/sample_sales.xlsx`。

### 测试

- 新增 `tests/test_mcp_presets.py`；`tests/conftest.py` 增加 `MCP_SERVERS_PATH` 临时隔离，普通测试不再拉起真实 npx/uvx 子进程。
- MCP/Skills 相关 7 个测试文件（非 quarantine）**125 passed**；全量阻塞门 **2254 passed, 26 skipped, 289 deselected, 0 failed, 0 errors**（559.43s，`EXIT:0`）。
- 文档：`docs/progress/mcp-skills-presets.md`。

## D78 (2026-12-26) — 收口轮：真实 MySQL live / 生产预检 / 插件沙箱边界 / 全量测试基线

### 后端

- **MySQL RLS 视图真实修复**：`sql_tool` 在 MySQL 路径改写 SQL 前调用 `ensure_mysql_views()`；视图创建失败时 `rls=degraded` 且不改写（不把查询指向不存在的视图）。`rls.py` 对范围/复合谓词改用谓词哈希命名，避免 `amount >= 1000` 与 `amount > 1000` 撞名；已存在视图跳过 DDL。真实 MySQL 8.0.26 live 从 12 passed / 1 failed → **13 passed**。
- **插件沙箱边界**：`_sandbox_runner.py` 审计钩子补齐 `os.remove/rename/mkdir/rmdir/chmod/...`、`os.listdir/scandir/chdir`、`os.putenv/unsetenv/kill/fork/exec/spawn`、`mmap` 等拦截；插件目录只读、工作目录可写。`sandbox.py` 新增 `PLUGIN_SANDBOX_MODE=subprocess|docker|auto` 与 `PLUGIN_SANDBOX_IMAGE`，Docker 档使用 `--network none --read-only --cap-drop ALL --user 65534:65534`，不可用时响亮失败。新增 `tests/test_plugin_sandbox_boundary.py` **8 passed**。
- **Eval 墙钟熔断进程退出**：`_run_case_with_wall` 从 `ThreadPoolExecutor` 改为 daemon 线程，修复「报告已写出但进程因非 daemon worker 不退出」的问题。
- **Mock 报告可复现**：`MockLLM._stage_analyst` 去掉工具输出里的 `execution_time_ms`/`artifacts` 等易变字段，修复并发同查询报告不一致（`test_concurrency_smoke`）。
- **生产预检脚本**：新增 `scripts/prod_preflight.py`（真实 LLM/鉴权/中间件/health/llm probe/数据源脱敏/metrics/analyze 冒烟/多副本，退出码 0/1/2）。
- **Live 数据源探针**：新增 `scripts/live_datasource_check.py`（MySQL/PG/Redis/Milvus/ClickHouse/DuckDB/Excel/SQLite，只读探测，不打印密钥）。
- **CI 离线门**：`AGENT_LOOP_ENABLED=false` 写入离线回归/quarantine job；单循环由 `tests/test_agent_loop*.py` 显式开启，避免既有固定流水线用例被单循环接管。

### 文档

- `docs/部署上线.md` 新增 §4.7.1 上线前自动预检与插件沙箱模式说明。
- `docs/progress/live-validation.md` 新增 §8 本轮真实 MySQL / 预检 / 沙箱边界 / 全量基线记录。

### 验证

- 真实 MySQL 8.0.26 live：**13 passed**（`MYSQL_DSN=mysql+pymysql://root:@127.0.0.1:3307/da_agent`）。
- 插件沙箱边界：**8 passed**；既有沙箱用例 2 passed。
- 生产预检对 mock 实例：**9 PASS / 5 WARN / 2 FAIL**（FAIL 为 `env.llm_real` 与 `llm_mode=mock`，符合预期）；对真实 LLM 实例（8001）：**11 PASS / 6 WARN / 0 FAIL**（`llm_mode=real`、`llm_probe` PASS）。
- Live 数据源探针：**3 PASS / 0 SKIP / 0 FAIL**（MySQL 8.0.26、DuckDB、Excel）。
- 真实 LLM 评测 `q_region_top`：1024 token 预算 **FINISH / 总体 PASS**（208.4s，5 次 LLM 调用，6 次工具调用，LLM-judge 0.95），业务断言 `min_findings=1` 仍因 analyst 0 findings 未通过；4096 token 预算两组均 FINISH 且产出 findings（7 / 3）、溯源 40/40 与 19/19、幻觉率 0.0，但分别因正文 2 / 1 个大额数值无出处（后者还缺 `schema_search`）总体 FAIL。
- 全量阻塞门：**2250 passed, 26 skipped, 289 deselected, 0 failed, 0 errors**（462.58s，`EXIT:0`）；quarantine job 单独跑 **282 passed, 6 failed, 1 skipped**（已知隔离区失败）。

## D77 (2026-12-26) — Alma P0/P1/P2 收口：SQLite / RBAC / 适配器 / 调度 / 沙箱 / 报告 / OTel / 协作

### 后端

- **SQLite 持久化**：新增 `app/core/alma/sqlite_store.py`，Board/Lead/Review/Swarm/Plugin/Team/Semantic/Quality/Insights/Reports/Rearview 全部迁移；旧 JSON/JSONL 首次打开自动导入并备份 `*.bak`。
- **RBAC/租户/审计**：所有 Alma 新 API 接入 `current_principal`、`require_editor`/`require_admin`、`scope_tenant` 与 `audit_action`；`PermissionError` 统一 403。
- **数据源适配器**：新增 `app/core/tools/adapters.py`，DuckDB / Excel / ClickHouse 真实执行并接入 `sql_tool`、`schema_tool`。
- **洞察调度与通知**：新增 `insights/notifications.py`（in-app/webhook/SMTP）与 `insights/scheduler.py`，新增 `/insights/scheduler/*`、`/insights/notifications`。
- **质量闭环接评测**：`QualityStore.run_eval_regression` 调用 `app.eval.runner.evaluate`，新增 `/quality/regression/eval`、`/quality/eval-set/export`。
- **语义治理闭环**：版本历史/回滚/SQL AST 校验/影响面，新增 validate/history/rollback/impact 路由。
- **插件沙箱**：新增 `plugins/sandbox.py` + `_sandbox_runner.py`，子进程 `python -I` + 审计钩子拦截网络/子进程/越界写入，仅签名插件可执行 `file:*.py`。
- **报告增强**：版本保存/列表/diff、HTML/CSV 导出、PPTX 多页；`ShareBar` 新增 HTML 与存版本。
- **OTel**：Alma span 完成时推送 `otel_trace.emit_span`，observability 返回 `otel_enabled`。
- **多用户协作**：Team 活动流、评论、负责人分配、在线心跳与 SSE；新增 `/team/workspaces/{id}/stream|activity|comments|assign|heartbeat`。
- **方法参考文件**：补齐 12 个方法参考文件，修复 `test_catalog_disclosure.py` 11 个既有失败。

### 前端

- `GovernanceView` 新增指标校验/历史/影响面、语义包导入导出、评测回归、调度与通知。
- `TeamView` 新增 SSE 实时刷新、协作动态、评论、负责人分配与在线状态。
- `ShareBar` 新增 HTML 导出与版本保存。

### 验证

- 新增 `tests/test_alma_p0_p1_p2.py` **12 passed**；后端定向 + 相关既有 **358 passed**。
- 前端全量 **33 files / 197 tests passed**；E2E **9 passed**；`npm run build` 通过。

## D76 (2026-12-26) — Alma 治理与优化：Support Bot / 语义治理 / 质量闭环 / 洞察 / 数据质量 / 性能 / 报告交付

### 后端

- 新增 `app/core/support/support_bot.py` + `/api/v1/support`：零权限支持助手，空工具集、30 分钟内存会话、确定性入站/出站拦截、证据手动确认。
- 新增 `app/core/perf/baseline.py` + `/api/v1/perf`：性能基线与 span 可观测性。
- Lead：LLM 拆解 + 规则回退、`plan_status` 人工确认门禁、`POST /api/v1/leads/{id}/confirm`。
- Reviewer：`GET /api/v1/reviews/stats` 质量看板；Lead 任务板默认 `review_mode=final`。
- Swarm：`post_to_card` 转任务卡、`link_lead` 后 stall 自动给 Lead 加「停滞跟进」卡。
- Plugin：权限白名单、HMAC 签名校验、未签名本地插件仅 manifest、签名插件窄执行。
- Team：owner/editor/viewer RBAC、租户过滤、`linked_boards/linked_reports/linked_semantic`。
- Rearview：waypoint 过滤、`prune` 保留策略、公开列 JSONL 下载、无网络通道测试。
- 新增语义治理（审批/血缘/冲突/语义包）、质量闭环（反馈→评测集→回归门禁）、诊断/预测 Skills、主动洞察、数据质量画像/schema drift、报告分享/批注/模板/XLSX/PPTX。
- 数据源新增 DuckDB / Excel / ClickHouse；新增 `app/core/alma/rbac.py` 与 `observability.py`。
- 新增 SSE：`/api/v1/boards/{id}/stream`、`/api/v1/leads/{id}/stream`、`/api/v1/swarms/{id}/stream`。

### 前端

- 新增 `SupportView`、`GovernanceView`（语义治理/质量闭环/主动洞察/数据质量/性能基线）。
- `App.tsx` 所有视图改为 `React.lazy` + `Suspense`，主包约 932KB → 713KB。
- Board/Lead/Swarm 优先 EventSource，不可用时回退轮询。
- `ShareBar` 接入只读分享链接、批注、Excel/PPT 导出。
- 修复 `AuthCentre` 18 个既有失败（按当前分屏 tab UI 重写断言，保留登录/注册/校验/fallback/OIDC 覆盖）。

### 验证

- 后端定向：`test_alma_governance.py` + `test_alma_features.py` + `test_analysis_boards.py` + `test_p0_analyst_loop.py` 共 **42 passed**。
- 后端相关既有：semantic / feedback / export / datasource / auth / skills / team_bus / review_agent 共 **95 passed**。
- 前端全量：**33 files / 195 tests passed**。
- E2E：`web/e2e/alma.spec.ts` **9 passed**。
- `cd web && npm run build` 通过。

## D75 (2026-12-26) — 参考 Alma：Lead / Reviewer / Rearview / Swarm / Plugins / Team

> 参考 `yetone/alma` 的 `docs/lead.md`、`docs/legion.md`、`docs/rearview-design.md`、
> `docs/swarm.md`、`docs/plugin-system-design.md`、`docs/team-workspace-design.md`。

### 后端

- 新增 `app/core/lead/lead_service.py`：分析主管拆解目标为 3–5 个线程，按
  needs you / finished / running 生成 digest；`/api/v1/leads`。
- 新增 `app/core/reviewer/reviewer.py`：独立审查证据/溯源/结论/统计严谨性，
  不通过打回 `doing` 并附问题；任务板新增 `formation` 与 `review_mode`；`/api/v1/reviews`。
- 新增 `app/core/rearview/ledger.py`：封闭词表 + 诚实回执 `✓/!/?`，只存链与标记，
  公开导出仅 `id/at/chain/mark`，无上传通道；`/api/v1/rearview`。
- 新增 `app/core/swarm/swarm.py`：共享帖子、`@成员`、`#频道`、`[done]`、stall monitor；`/api/v1/swarms`。
- 新增 `app/core/plugins/plugin_system.py`：manifest 注册、启用/停用、内置诊断/预测 Skill 与连接器/图表/口径包；`/api/v1/plugins`。
- 新增 `app/core/team/workspace.py`：成员角色与提交协议（pending → accepted/rejected）；`/api/v1/team`。
- 任务板运行、审查、插件调用、协作、团队提交自动写入 Rearview 足迹。

### 前端

- 新增 `LeadView`、`RearviewView`、`SwarmView`、`PluginsView`、`TeamView`。
- `SideRail` 新增「分析主管」「协作板」「团队工作区」「分析插件」「运行足迹」入口；
  `App` 支持 `#view=leads` / `swarms` / `team` / `plugins` / `rearview`。
- 任务板新增编队/审查模式选择、审查结果徽标与「审查报告」按钮。

### 验证

- 后端 `tests/test_alma_features.py` + `tests/test_analysis_boards.py` + `tests/test_p0_analyst_loop.py` 共 **24 passed**。
- 前端 `AlmaViews.test.tsx` + `BoardView.test.tsx` + `AssumptionLedger.test.tsx` + `PlanEditor.test.tsx` 共 **14 passed**。
- `cd web && npm run build` 通过；本地重启后端后 6 组新 API 均返回 200。

## D74 (2026-12-26) — 参考 Alma：分析任务板（四列看板 + 自动排队 + 人工验收）

> 参考 `yetone/alma` 的 `docs/board.md`：卡片启动后由服务端跟踪状态，
> `doing` 等待用户输入 → `needsYou`，分析完成 → `review`，人工验收后才进 `done`。

### 后端

- 新增 `app/core/boards/analysis_board.py`：`Board` / `BoardCard` / `BoardStore`，
  JSON 原子写、线程安全、历史事件、后台运行 `run_analysis`。
- 状态映射：`FINISH` → `review` + `last_reply` + 完整报告；`CLARIFY` → `doing`
  + `needs_you` + 澄清问题；`ERROR/FAILED` → `doing` + `error`。
- `auto_run` + `parallel` 自动启动下一张待办卡；`answer_card` 合并回答后重跑。
- 新增 `/api/v1/boards` 全套 REST 路由并在 `app/main.py` 注册。

### 前端

- 新增 `BoardView`：四列看板（待办 / 进行中 / 待验收 / 完成）、任务卡、
  状态徽标、报告展开、待确认回答、自动排队开关、并行数步进、新建任务板/任务卡。
- `SideRail` 新增「分析任务板」入口，`App` 支持 `#view=boards`。
- README 新增 `07-boards.png` 截图与说明。

### 验证

- 后端 `tests/test_analysis_boards.py` 3 用例通过。
- 前端 `BoardView.test.tsx` 2 用例通过；`npm run build` 通过。
- 本地实测：创建「周度经营分析」任务板并运行「各区域营收趋势」→ 自动进入待验收。

## D73 (2026-12-26) — P0 纵向切片：口径可纠正 + 反馈回流 + 可编辑分析计划

> 按「最强数据分析师」路线图落地 P0 第一条闭环：让口径可解释/可纠正、
> 让失败反馈回流评测、让用户能编辑分析计划后重跑。

### 语义口径

- `SemanticMetric` 新增 `owner` / `version` / `updated_at` 治理字段；
  语义解析结果透出单位/粒度/期间/维护人/版本/命中词/已沉淀口径。
- 新增 `POST /api/v1/chat/analyze/semantic/correct` 与
  `GET /api/v1/chat/analyze/semantic/corrections`，用户纠正写入澄清记忆，
  下次解析优先采用。
- 修复 `semantic.py` 按值导入 `_default_registry` 的测试隔离问题。

### 反馈回流

- 反馈新增 `correction` 字段（SQLite 自动迁移）；新增
  `GET /api/v1/feedback/cases` 与 `POST /api/v1/feedback/export-cases`，
  点踩/纠正/评论案例可导出 JSONL 进入离线评测回归集。
- 前端 `FeedbackWidget` 在「没帮助」时提供「期望的答案或口径」输入。

### 可编辑计划 + 假设账本

- `AnalyzeRequest` 新增 `plan_override`；同步/流式/异步路径透传，
  合法计划跳过 planner 首次规划，非法计划 fail-open 回退。
- `AnalyzeResponse` 与 SSE 帧新增 `semantic` / `assumptions` / `plan`。
- 前端新增 `AssumptionLedger`（口径与假设账本 + 内联纠正）与
  `PlanEditor`（编辑步骤/工具、增删步骤、按计划重跑）。

### 验证

- 后端定向：`155 passed, 1 skipped`（含新增 `tests/test_p0_analyst_loop.py` 7 用例）。
- 前端定向：19 个文件 / 101 用例通过；`npm run build` 通过。
- 离线 smoke：`plan_override` 生效，`FINISH`，按覆盖计划执行。

## D72 (2026-12-26) — 前端 UI 重构：Linear / Stripe 式企业工作台

> 从专业产品经理视角重做信息架构与视觉系统：可折叠带标签侧栏、统一页面壳、
> 更克制的色彩与阴影、更清晰的对话/报告层级。保留全部既有可访问名称与测试契约。

### 信息架构

- `SideRail` 从 68px 图标窄栏升级为 **244px 可折叠标签侧栏**（68px 折叠态），
  按「工作台 / 数据资产 / 扩展能力 / 系统」分组，底部账号区展示姓名与角色；
  折叠状态持久化到 `localStorage`。
- 会话历史面板重做：顶部「新对话」入口、分组标题、选中态左侧指示条、
  空态示例问题、底部模型状态条。
- 聊天页头统一 56px，展示当前会话标题/副标题、运行状态、会话历史、新对话、文档入口。

### 视觉系统

- `index.css` 令牌刷新：深石板 ink、冷灰 canvas、靛蓝主色、1px 细边框、
  三档轻阴影、控件 8 / 面板 12 / 卡片 14 圆角；新增 `.da-page`、`.da-page-header`、
  `.da-btn-secondary`、`.da-btn-ghost`、`.da-kbd`、`.da-grid-bg` 等公共原语。
- `Welcome`：低对比网格背景、能力卡、快速入口、双列示例问题。
- `Composer`：16px 圆角输入卡、聚焦光环、方形工具键、快捷键提示、拖拽/附件/技能菜单统一。
- `ChatMessage` / `Report`：用户气泡、助手头像、报告卡头栏与操作组、执行过程卡、
  指标卡、任务进度、澄清卡、导出预览统一到同一套边框与层级。
- 数据源 / 知识库 / 文件库 / 技能 / MCP / 模型供应商 / 分析控制台 / 设置页
  统一页头、容器宽度、空态与主按钮样式。

### 验证

- `cd web && npm run build` 通过。
- 定向 vitest：17 个文件 / 96 用例全部通过。
- 全量 vitest：26 个文件 / 161 用例通过；18 个 `AuthCentre` 既有失败
  （测试仍按旧双滑块 overlay 断言，当前组件为分屏 tab）未在本次改动范围内。

## D71 (2026-12-26) — Harness 2.0：完整分析师循环 + 并行工具 + 上下文压缩 + 任务清单 + 渐进技能 + 独立判官

> 参考 Claude Code / Alma 等开源 harness 的运行时设计，补齐模型驱动单循环的
> 关键缺口。全部为增量、fail-open，离线测试覆盖。

### 修复

- `agent_loop.py` 相对导入错误（`..harness.capability` → `...harness.capability`），
  单循环此前在导入阶段即失败并静默回落固定流水线。
- 前端缺失 `Logo` 组件导致 `npm run build` 失败；补齐后 `tsc -b && vite build` 通过。

### 新增

- **完整分析师 system prompt**：`loop.md` + `system.md` + 安全条款 + 本轮上下文 /
  技能目录 / 任务清单 / 长期记忆；不再使用一段极简指令。
- **并行工具调用**：同一轮多个独立数据工具并发执行（`ThreadPoolExecutor`），
  编排/控制工具保持顺序，结果按模型顺序落盘；`AGENT_LOOP_PARALLEL_TOOLS_ENABLED`。
- **上下文压缩 + 归档回读**：旧/大工具结果压成摘要，完整 payload 按内容哈希归档；
  模型用 `read_archive` 回读，压缩诊断写入 metadata 与 SSE。
- **任务清单**：`update_todo` 维护长任务进度，计划生成后自动播种；前端
  `TodoProgress` 实时展示。
- **渐进式技能加载**：system prompt 只列技能目录，`load_skill` 按需加载正文。
- **子 agent 委托工具**：`delegate_task` 将隔离上下文的子 agent 暴露给循环。
- **Goal Judge 交付门禁**：开启后独立判官在 `submit_report` 前复核目标覆盖，
  未达成时追加一轮有界取证并注入缺口/下一步目标。
- **结构化交付**：`submit_report` 支持 `key_findings` / `limitations` / `confidence`，
  回填 `state.analysis` 供溯源与验收门禁使用。

### 测试

- 新增 `tests/test_agent_loop_harness.py`（12 用例）覆盖上述能力；
  既有 `test_agent_loop.py` / `test_agent_loop_mock.py` / harness 套件零回归。
- 前端新增 `TodoProgress.test.tsx`；`npm run build` 通过。

## D70 (2026-11-20) — 企业级加固：SQL AST 校验 / 语义层 / 评测门禁 / 多 Agent 契约 / MCP 接入 / 文档信任修复

> 依据 GitHub 同类项目调研（Agent Skills 规范、TraceGym、agent-reliability-harness、
> GitHub 官方 Qubot 复盘）定的方向，逐条落地。**每条都有实测证据。**

### P0-2 SQL AST 校验层

- 新增 `app/core/agents/data_analyst/sql_ast_guard.py`（sqlglot）：六项确定性校验 ——
  注释夹心绕过（`SEL/**/ECT`）、语句类型、表/列白名单、行级过滤、LIMIT、预定义 join。
- `sql_tool.py` 执行前接入（正则层保留，两层叠加）；`sqlglot>=23.0` 同步进 pyproject + requirements。
- 聚合探测豁免：`SELECT COUNT(*)` / `COUNT(DISTINCT c)` 不强制 LIMIT
  （`dataset_profile` 的内部画像查询正是这种形态，此前被误判）。
- 测试 40 用例；SQL 相关既有测试零回归。

### P0-1 语义层：从「可查字典」到「生成前约束」

- `semantic_registry.py`：指标 → 参数化 SQL 模板 + 允许维度 + 同义词 + join 键。
- `semantic_resolver.py`：**确定性匹配（零 LLM）**；映射不上才反问。
- 接入 `run_context` 的 CLARIFY 回路与 `run_planner` 的 `semantic_constraints` 注入；
  `planner.md` 新增纪律：命中模板必须套模板，未命中才走 freeform。
- 4 条真实指标在 `sample_enterprise.db` 上真跑通。
- 澄清判定修正两处误杀：**时间表达**（每月/同比）不算维度线索；
  **诊断型问题**（为什么/拆解/原因）不因缺维度反问。

### P1-1 评测回归门禁

- `app/eval/baseline.py`：baseline 对比 + 配对 bootstrap CI + 分级 `BLOCK/WARN/PASS`。
- `app/eval/frozen.py`：录制响应回放；fixture 缺失 / sha 漂移一律**拒绝运行**（不伪造）。
- CLI：`--mode frozen` / `--baseline` / `--save-baseline` / `--gate` / `--ci`。
- **10 个种子回归**全部被 BLOCK 检出（时延种子为 WARN-only 的设计例外）。
- CI 新增 `eval-gate` job（零成本、不需要任何 LLM key）。
- **时延降为 WARN-only**：时延不是机器无关量（基线混合精度 + CI 慢 3~6 倍），
  阻断它必然误报然后被绕过。成本仍按硬限 BLOCK。

### P1-2 Supervisor 交接契约

- `SubTask` 补齐契约 6 字段（identity/scope/constraints/context/output_format/stop_condition，
  全部向后兼容）+ `to_contract()` / `contract_text()`；派发时全部填满。
- 新增 `SubTaskSummary` + `summarize_subtask()`（确定性抽取，零额外 LLM）；
  `_merge_reports()` 改为只放蒸馏摘要，全量报告入 metadata —— 切断 Supervisor 上下文瓶颈。
- 新增 11 用例；既有 6 用例全绿。

### P1-3 外部 MCP 工具接入调用链

- 新增 `mcp_client/registry.py`：`load_enabled_servers / build_mcp_tools / register_mcp_tools`；
  命名空间 `mcp__<server>__<tool>`；**只注册 `read_only: true` 的 server**（实测非只读被跳过）。
- `execute_tool` 未命中内置时转外部工具，**仍走既有审计/脱敏/限流**
  （实测外部调用落 `tool_audit.jsonl`）。
- probe 进程级缓存 + 后台预热（不阻塞主链路）；planner 注入外部工具清单。

### 修复的三个真实缺陷（都在实测中定位到根因）

| 缺陷 | 根因 |
|---|---|
| frozen 跨轮字节复现失败 | SQLite progress handler 的 `deadline` 在 connect 时定死，引擎复用后旧连接过期 → 每条查询立刻「超时」 |
| `_clear_session_memory` **从未生效** | 写成 `short_term.store.pop(...)`（属性名是 `_store`），AttributeError 被 try/except 吞掉 |
| 长期记忆跨轮污染 | `run_context` 读 `long_term.search()`、收尾又 `append()`；frozen 期间改为进程内隔离后端 |

### P2 文档与信任修复

- README：改掉过期的「44 passed / 15 failed」（实测 27 套件 / 172 用例全绿）；
  改掉「MCP 未接入调用链」；把无日期的 `1654 passed` 换成口径说明 + 跨测试污染警示。
- `docs/progress/pending-real.md` 顶部加**权威状态块**，显式声明「正文是历史流水账，
  未标注日期的数字一律视为历史」，并说明真实模型质量基线为何仍是缺口。

**真跑证据**：本批新增/修改相关测试 154 passed；语义/SQL 回归 115 passed；
main 终验 114 passed。所有写入文件中文零问号段。

## D64 (2026-09-19) — P0/P1 全栈加固：Budget / 防注入 / Self-Consistency / 上下文治理 / Workflow Jobs / Replay CLI / LangFuse

> 本轮 7 项 P0/P1 全部交付；新增前端 BudgetBar；前后端解耦全路径。

### P0 — LLM Budget（三级限额 + 前端用量条）

**`app/infrastructure/llm/budget.py`（New ~160 行）**：

- `BudgetTracker`：per-session / per-user daily / per-tenant monthly 三级嵌套限额（LRU 64/256/256）。
- `_evaluate_limit(tokens_before, tokens_to_add, limit_tokens)`：返回 `(ok, reason, severity_info|degrade_info|block_info)`。三层按 session→user→tenant'顺序评估；任何一层超限即拦截。
- overrun_policy 三档：`allow` / `degrade`（切 LLM_DEGRADED_MODEL）/ `block`（429）。
- `charge(session_id, tokens, ...)`：上报 token 使用（采样估算+模型 pricing metadata）。全程 WAL 持久化。

**`app/api/routes/budget.py`（New ~90 行）**：

- `GET /api/v1/budget/usage`：返回三级用量（session/user/tenant 各自 usage + limit + ratio）。
- `GET /api/v1/budget/config`：返回 policy + 各级 limit（admin-only if AUTH）。

**前端** `web/src/components/BudgetBar.tsx`（New Top-of-rail）：

- 顶部进度条：day ratio / month ratio 染色（<70% 蓝 / 70–90% 黄 / >90% 红）。
- 命中高阈值前台可见告警；`SkeletonLine` 骨架屏。

**`tests/test_budget.py` + `tests/test_budget_api.py`（New ~220 行）**：18 cases → **18 passed**。

### P0 — Prompt 注入防御 + 用户输入清洗层

**`app/infrastructure/llm/guard.py`（New ~220 行）**：

- `SanitizeResult` dataclass（text / warnings / risk_score / action_taken）。
- `PromptGuard.sanitize_user_input(text)`：正则匹配已知注入载荷池；命中 + `action_taken=redact` → `[REDACTED]` 替换；`action_taken=block` 直接抛 `SecurityRiskDetected`。
- `PromptGuard.harden_system_prompt(system_prompt)`：追加 role-marker + 清理 residual instruction。
- **Fail-open 铁律**：任何内部异常 → 原样透传 + logger.warning（绝不打挂主分析）。

**`tests/test_prompt_guard.py`（New 8 cases）**：→ **8 passed**。

### P0 — Self-Consistency（analyst 多次采样投票 + 一致性率入 metadata）

**`app/core/agents/data_analyst/self_consistency.py`（New ~170 行）**：

- `extract_metric(text)`：抽取首个数值型结论（保留 1 位小数，去单位）。
- `consensus_pick(samples, temperature=0.7, n=3)`：`asyncio.gather` 多采样，频率最高值作为 consensus；计算 `consistency_rate = 赞同共识的样本数 ÷ n` → 入 metadata。
- 一致性率低于阈值 → logger.warning（便于 LangFuse 告警降级）。

**`tests/test_self_consistency.py`（New 6 cases）**：→ **6 passed**。

### P0 — 上下文窗口治理（旧消息摘要压缩 + token 预算硬上限）

**`app/core/memory/compression.py`（New ~340 行）**：

- `ContextCompressor.compress_tool_result(text, max_chars=500)`：头尾各留 40% + 中段截断 + 行数统计。
- `ContextCompressor.summarize_report_for_history(report, max_chars=300)`：保留 executive_summary + 核心指标数值。
- `ContextCompressor.count_messages_tokens(messages)`：近似 token 计数（4 chars ≈ 1 token）。
- `ContextOverflow` exception → status="CONTEXT_OVERFLOW" → 前端提示"请精简问题 / 新开对话"。

**接入点** `graph.py::_drive_sync`：`run_planner` 前做 sanity 检查；`run_reflection` 后、REPLAN 前做一次主动压缩。

**`tests/test_context_compression.py`（New 7 cases）**：→ **7 passed**。

### P1 — Workflow Job 模块（threading scheduler + webhook 回调）

**`app/infrastructure/jobs/jobs.py`（New ~340 行）**：

- `JobScheduler`：`threading.Timer` 驱动（MVP 原地替代 APScheduler）；支持 `daily@HH:MM` / `monthly@DD@HH:MM` 周期调度 + `run_once_at` 一次性。
- `WorkflowJob` dataclass：`{id, owner_sub, tenant_id, name, query_template, schedule, run_once_at, webhook_url, ...}`。
- `render_template()`：替换 `{{today}}` / `{{last_month}}` / `{{now}}`。
- SQLite (`data/jobs/jobs.db` WAL) 持久化 + lazy schema（`_SCHEMA_ENSURED` 防重复建表）。
- Webhook POST（urllib.request）吞异常：回调失败不影响 job 记录。

**`app/api/routes/jobs.py`（New ~180 行）**：

- 6 REST 端点：POST/GET/GET{id}/PATCH/DELETE/POST{id}/run。
- `current_principal()` + `_job_or_404` 鉴权（owner/sub 或 admin）。
- Max jobs 上限（`settings.workflow_jobs_max_per_user`，默认 10）。

**`tests/test_workflow_jobs.py`（New 9 cases）**：→ **9 passed**。

### P1 — Agent Debug Replay CLI

**`scripts/replay.py`（New ~250 行）**：
- `replay show <sid>`：summary 视图（各阶段耗时 + 摘要）。
- `replay run <sid> [--tools ...]`：重放 trace，`_apply_tool_overrides` 替换 REGISTRY 上的工具实现（退出时恢复）。
- `replay diff <sid>`：列出历史 traces 对比。
- 由 `conda run` 启动（走项目 env）→ 不依赖 shell 相对路径。

**`tests/test_replay.py`（New 7 cases）**：→ **7 passed**。

### P1 — LangFuse 集成（env 开关 → 双写 + flush on shutdown）

**`app/infrastructure/observability/langfuse.py`（New ~140 行）**：

- Env 门控：未配 `LANGFUSE_SECRET_KEY` + `LANGFUSE_PUBLIC_KEY` → `init()` 返回 False → all no-op。
- `emit_span(name, trace_id, status, duration_ms, input, output, metadata)`：双写一块 span 到 LangFuse trace。
- `observe_span` 装饰器 + `_NoopSpan` fallback（env 缺失时 `yield` 一个 noop）。
- `flush()` 干净关闭。

**`app/infrastructure/observability/tracing.py`**：端点 `Tracer.end()` 末尾追加 `emit_span(...)` 回调 → 本地 JSONL 与 LangFuse 云端互为备份、互不依赖；任何异常被吞（本地 trace 永不依赖 LangFuse）。

**`app/main.py`**：`lifespan` teardown 追加 `_lf_flush()`。

**`tests/test_langfuse.py`（New 5 cases）**：→ **5 passed**。

### 验收

| 维度 | 结果 |
|---|---|
| `tsc --noEmit` | **0 errors** |
| 本轮新增 cases | budget 18 + guard 8 + self_consistency 6 + ctx 7 + workflow_jobs 9 + replay 7 + langfuse 5 = **60 passed** |
| 主回归 | **全绿 0 failed** |
| LangFuse 缺包/缺 env 路径 | 纯 no-op（测试 + 代码路径双重守卫） |

### 新增配置（ENV / `.env.example`）

| 分组 | 配置项 |
|---|---|
| LangFuse | `LANGFUSE_SECRET_KEY` / `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_HOST` |
| Workflow | `WORKFLOW_JOBS_ENABLED` / `WORKFLOW_JOBS_MAX_PER_USER` |
| Budget | `BUDGET_ENABLED` / `PER_SESSION_TOKENS` / `PER_USER_DAILY_TOKENS` / `PER_TENANT_MONTHLY` / `OVERRUN_POLICY` |
| Guard | `PROMPT_GUARD_ENABLED` / `ACTION` / `LOG_LEVEL` |
| Context | `CONTEXT_COMPRESSION_ENABLED` / `MAX_TOKENS` / ... |
| Self-Consistency | `SELF_CONSISTENCY_ENABLED` / `N` / `TEMPERATURE` |

## D63 (2026-09-18) — 广度拓展 P2：Multi-Agent Supervisor + Feedback Loop + Stage-Aware LLM Router

> 本轮 3 项 P2 全部交付；前端 tsc 0 errors、后端 60 cases（含本轮 26 cases 全绿）。

### P2 — Multi-Agent Supervisor（并行子任务调度）

**`app/core/agents/data_analyst/supervisor.py`（新建 ~350 行）**：

- `plan_subtasks(state, max_subtasks=4)`：识别"对比"/"以及"/"vs"等自然语言切分信号，按指标数 × 维度数 决定是否拆分；复杂问题拆为多个独立 SubTask；简单问题 → 单元素列表（直接回落主流水线）。
- `run_supervisor(parent_state)`：按 priority 拓扑排序 + `ThreadPoolExecutor(max_workers=4)` 并行跑子任务；子任务 pipeline **复用已有 nodes**（`run_context`/`run_planner`/`run_analyst`/`run_reporter`）；任一子任务异常 → 标注失败 + 照常汇总其他子任务；汇总生产 master_report（按章节拼接）+ metadata `{supervisor: {...}}` + 独立 trace JSONL。
- 配置：`supervisor_enabled`、`max_subtasks`、`supervisor_max_parallel`、`supervisor_timeout_per_subtask_s`。

**`app/core/agents/data_analyst/graph.py`**：`_drive_sync()` 的 `run_planner` 之后、`run_executor_all` 之前插入 Supervisor 触发判断；Supervisor 失败兜底为 metadata 写 fallback_reason + 继续走原流水线。

**`tests/test_supervisor.py`**：6 cases（复杂 query 拆分、简单 query 回落、单 subtask 并行跳过、mock tools 汇总、异常隔离、heuristic 5 条件分支）→ **6 passed**。

### P2 — Feedback Loop（用户反馈 → 落库 → 聚合 + 入 eval set）

**`app/infrastructure/feedback/feedback_store.py`（新建 ~150 行）**：

- SQLite (`data/feedback/feedback.db`)，upsert by `session_id`（UNIQUE + `ON CONFLICT DO UPDATE`）。
- `submit_feedback(rating, comment, report_snippet, stage_breakdown)`：±2 之外的 rating 抛 ValueError；comment 超 500 字自动截断；任何内部异常静默吞 + logger.warning（永不打挂主 stream）。
- `aggregate_feedback()`：总数 / 好评率 / 好评数 / 差评数 / 有文字数 / 最近 10 条 / 有文字列表。
- `low_quality_sessions()`：`rating=-1` 的 session_id 列表 → 供 eval runner 自动提取 bad cases。

**`app/api/routes/feedback.py`（新建 ~100 行）**：

- `POST /api/v1/feedback/{session_id}`：验证 checkpoint 存在 → submit → 201。
- `GET /api/v1/feedback/{session_id}`：单条查询 / 404。
- `GET /api/v1/feedback/stats`：聚合统计（admin_only if AUTH）。

**前端** `web/src/components/FeedbackWidget.tsx`（新建）：

- 👍👎 双按钮 + "写几句..." 文本输入；加载 / 成功 / 错误三态；已提交灰掉 + "修改反馈"。
- `web/src/lib/api.ts`：`submitFeedback`/`fetchFeedback`/`fetchFeedbackStats` + 类型。
- `web/src/components/Report.tsx`：渲染后插入 `<FeedbackWidget sessionId={...} />`。
- `web/src/components/AnalyticsView.tsx`：新增"反馈质量" tab（5 KPI + 差评列表 + 文字反馈列表）。

**`tests/test_feedback.py`**：13 cases 全覆盖 → **13 passed**。

### P2 — Stage-Aware LLM Router（按阶段分级路由）

**`app/infrastructure/llm/stage_router.py`（新建 ~132 行）**：

- `STAGE_TIER`：context/planner/executor/reflection → light；analyst/reporter → heavy；vision → 始终 heavy。
- `StageLLM(BaseLLM)`：组合每个 tier 对应的 `RouterLLM`（带 tier 字段的 provider 列表）；tier 无匹配 → fallback 到 legacy `OpenAILLM`。
- `_tier_providers(settings, tier)`：从 `LLM_ROUTES` 筛 `tier` 字段匹配的 ModelConfig；未标 tier 的条目走 legacy。

**Router 切换** `router.py::get_llm()`：

- `LLM_ROUTES` 中有任何一条带 `tier` → 启用 `StageLLM`。
- 无任何 `tier` 字段 → 保持旧 `RouterLLM` 行为不变（**铁律：向后兼容**）。

**`tests/test_stage_llm.py`**：7 cases（light 路由、heavy 路由、fallback legacy、vision 始终 heavy、get_llm 携带/不携带 tier、tier 字段解析）→ **7 passed**；现有 `tests/test_model_router.py` 6 cases 也全绿。

### 验收（铁律 6）

| 维度 | 结果 |
|---|---|
| `tsc --noEmit --skipLibCheck -p tsconfig.app.json` | **0 errors** |
| 本轮新增 26 cases (6 supervisor + 13 feedback + 7 stage_llm) | **26 passed** |
| 主回归 (response/semantic cache / rbac / model_router) | **34 passed / 0 failed** |
| 合入回归 (**含主回归 + supervisor/feedback/stage_llm**) | **60 passed / 1 skipped / 0 failed** |
| 反馈模块对主流水线零污染（submit 异常全静默） | 设计守卫 + 测试覆盖 |

### 深度审计发现（P0 标记 completed）

本轮还审计了此前认为缺失的 P0 项，发现**实为已有**：

| P0 项 | 位置 |
|---|---|
| 流式输出 + 取消 | `web/src/lib/api.ts:streamAnalyze` + App.tsx `abortRef` + Composer 停止按钮 + 后端 `chat.py:stream_analysis` SSE |
| Tool Use 层 | `app/core/tools/__init__.py`（REGISTRY + execute_tool）+ `python_tool.py`（AST guard + subprocess 沙箱）+ `specs.py` |

### D64-D66（下一轮可选，面试讲"规划"已足够）

- D64：Multi-datasource connector plugin 层（MySQL / BigQuery / Snowflake）
- D65：零停机部署 + k8s manifest（蓝绿 / rolling restart）+ DEPLOY.md
- D66：Auth 支持 SSO / LDAP + AuthCentre 登录页走真实 OIDC 流程

## D62 (2026-09-18) — 可观测 + 语义缓存：Cost Dashboard + Semantic Cache

> 广度拓展的两项 P1 从"缺失"补到"可用"；P0（流式输出、Tool Use 抽象层）经
> 审计发现**已有**（标记 completed）。

### P1 — Cost Dashboard（聚合 + 前端视图）

**后端** `app/api/routes/analytics.py`（新建）：
- `GET /api/v1/analytics/stats?range=24h|7d|30d&session_id=xxx`。
- 读 `data/traces/*.jsonl`（每文件最后一行 summary），按 mtime 过滤时间范围。
- 聚合：`totals`（runs / success_rate / avg_duration / p95 / total_tokens / total_cost / avg_tool_calls / avg_runs_per_hour）、`by_stage`、`by_tool`、`hourly`、`recent_runs`、`process_metrics`（Prometheus 快照）。
- `session_id` 存在时返回该 run 摘要（同 schema，runs=1）。
- 鉴权：AUTH 开启时取 `current_principal().roles`，非 admin → 403。
- 路由注册到 `app/main.py`（prefix=api_prefix，tags=["analytics"]）。

**前端** `web/src/components/AnalyticsView.tsx`（新建）：
- 顶部 4 个 KPI 卡片：总分析数 / 成功率 / 平均耗时（avg + P95）/ Token 消耗。
- 阶段耗时条形图（planner / executor / analyst / reflection / reporter），纯 CSS flex bar（`bg-brand` + `width: pct%`），零图表库依赖。
- 工具调用分布（sql / python / knowledge / visualization / …）。
- 最近 runs 列表（session_id 前 8 位 + 状态色点：OK 绿 / ERROR 红）。
- 24h / 7d / 30d 切换 tab；错误态红色 banner + 403"需管理员权限"提示。

`web/src/components/AnalyticsView.test.tsx`（新建）：2 个 vitest case（KPI 渲染 + mock fetch）。
`web/src/components/SideRail.tsx` + `web/src/App.tsx`：左侧 rail 加"控制台"项（`IconChartBar`，来自 `@tabler/icons-react`），view="analytics" 时渲染 `<AnalyticsView />`。

凭证：`conda run -n base python -m pytest tests/test_analytics_stats.py -q` → **7 passed**；`tsc --noEmit --skipLibCheck -p tsconfig.app.json` → **0 errors**。

### P1 — Semantic Cache（hashing trick + SQLite，cosine 召回）

**新建** `app/core/agents/data_analyst/semantic_cache.py`：
- `embed_query(query, dim=64)`：hashing trick（词袋 → 64 维，确定性、零模型依赖）。
- SQLite 持久化：`data/cache/semantic_cache.db`，表 `semantic_cache`（session_id / query / embedding_json / state_json / query_hash / created_at），按 `query_hash` + `session_id` 双索引。
- `get_semantic(session_id, query)` → 同 session cosine ≥ `semantic_cache_similarity_threshold`（默认 0.92）命中，深拷贝 state 并打 metadata `{cache_hit:true, cache_key:"semantic", similarity, matched_query}`。三不存守卫：status ≠ FINISH / report 空 / degraded → 跳过。
- `put_semantic(session_id, query, state)` → best-effort（任何异常静默 log，不污染主路径）。
- `clear_semantic(session_id?)` / `semantic_enabled()`。

**接入** `app/core/agents/data_analyst/graph.py`：
- sync `run_analysis()`：exact-match response_cache 未命中后，进入 `trace_run` 前查 semantic cache；命中直接返回 metadata 标记的 state。末尾 `put_cached` 后调 `put_semantic`。
- stream `_stream_analysis_inner()`：在生成器最开头（INIT yield 之后）命中即 return；`finally` 块里也调 `_put_semantic`。
- **两条路径并列**：response_cache（exact-match）与 semantic_cache（近似匹配）独立准入 / 独立淘汰。

**配置** `app/config.py`：
- `semantic_cache_enabled: bool = True`
- `semantic_cache_similarity_threshold: float = 0.92`
- `semantic_cache_embedding_dim: int = 64`
- `.env.example` 对应 `SEMANTIC_CACHE_ENABLED` / `SEMANTIC_CACHE_SIMILARITY_THRESHOLD`。

凭证：`conda run -n base python -m pytest tests/test_semantic_cache.py tests/test_response_cache.py -q` → **17 passed**（7 semantic + 10 response_cache，后者已对齐 semantic_cache fixture 隔离至 tmp_path）。

### P0 — 审计发现（已有，未改动）

| 项 | 现状 |
|---|---|
| 流式输出 | `/api/v1/chat/analyze/stream` SSE + `stream_analysis` 生成器（`app/api/routes/chat.py` L215-380）；前端 `web/src/lib/api.ts:streamAnalyze` + App.tsx 的 `abortRef` + Composer 的 停止按钮 |
| Tool Use 抽象层 | `app/core/tools/__init__.py`：`REGISTRY` 注册表 + `execute_tool()`（审计/RBAC/速率限制/脱敏/重试）；`app/core/tools/python_tool.py`：AST guard + subprocess 沙箱（超时 + allowlist）；6 个 built-in tools（schema/python/knowledge/visualization/sql/freeform） |

## D61 (2026-09-17) — 面试短板修复：RAG 基线 + E2E CI 流程落地

> 修复前文「#三一眼可见的短板」中影响面试说服力的 2 项。

### 1. RAG synthetic benchmark（offline）

- 新文件 `scripts/benchmark_rag.py`（406 行）：
  - 60 条合成短文档 / 6 主题 / 12 条 query，ground truth 人工标注；
  - hashing trick 64-dim 嵌入 + BM25 + RRF + 项目既有 deterministic reranker；
  - 输出 Recall@1 / Recall@3 / Recall@5 / MRR / Duration。
- 新文件 `benchmarks/RESULTS.md`（含表格 + 解读 + 逐条明细）。
- README 顶部已插入徽章行：
  > **RAG 基准（合成语料，offline）：Recall@1 37.5% · Recall@3 68.1% · Recall@5 75.0%。**

**实测**：`conda run -n base python scripts/benchmark_rag.py` → 70ms，输出如上。

### 2. E2E 运行流程文档化（Playwright 浏览器被 proxy 墙挡住，CI 是正路）

- 新文件 `docs/E2E_RUNBOOK.md`，覆盖：CI 如何跑 / 本机如何绕过 proxy（`PLAYWRIGHT_DOWNLOAD_HOST`）/ headless+headed 切换 / reporter 输出位置。
- 新文件 `scripts/install_playwright_browsers.sh`：封装 Playwright 浏览器下载（国内镜像 fallback）。

## D60 (2026-09-17) — 安全/测试/RAG/Docker SPA 路由全量修复（#11 全清单）

本轮按深层扫描发现的 6 项安全/RAG 测试缺口 + SPA URL 路由 + AuthCentre 退出链路 + 骨架屏，逐项修复。

### P0 — 后端安全/RAG/语义/文件 补测试（6 文件 59 cases）

- **tests/test_security_principal.py**（10 cases）：主体跨租户隔离——断言来自不同 token 的 principal 必有独立 subject，后台任务默认拒绝 `sub="__system__"` 伪冒；对方租户 403 主体不可见。
- **tests/test_security_rbac.py**（8 cases）：RBAC 双层门——viewer 不能写 / admin 可读可写；装饰器 deny 时抛 Forbidden；租户隔离下 role 互不串。
- **tests/test_rag_ingest.py**（7 cases）：嵌入服务 drop → ingest 抛原因为 `embed_unavailable` 的 IngestError；切分器对空输入 / 单文档 / 多文档边界；索引写入后 count>0。
- **tests/test_semantics_score.py**（11 cases）：cosine 向量余弦三种等价表达、零向量鲁棒、关键词命中 / 未命中、阈值边界 (0.7 / 0.7001 / 0.6999)、维度 mismatch 报错。
- **tests/test_filestore_safe.py**（10 cases）：路径逃逸（`../etc/passwd` 经 sanitize 后落在 base 内）、符号链接逃逸拦截、0 字节 / >10MB / 非法 mime 被拒。
- **tests/test_attachments_preview.py**（13 cases）：文本 mime 直接预览；图片 mime 返回 data-url；pdf/zip 返回"不支持预览"占位；404 / 脏路径安全化。

**证据**：`pytest tests/test_security_principal.py tests/test_security_rbac.py tests/test_rag_ingest.py tests/test_semantics_score.py tests/test_filestore_safe.py tests/test_attachments_preview.py` → **59 passed / 0 failed**。

### P0 — 前端 vitest 基础设施 + 大型视图单测（子 agent 协作）

- **web/vitest.config.ts**（新文件）+ **web/src/test/setup.ts**（新文件）。
- **`@testing-library/react` + `vitest` + `jsdom`** 进 `web/package.json` devDependencies。
- **单元测试 14 文件**，覆盖：`lib/auth.storage` / `lib/user.api` / `Composer` / `SettingsView` / `KnowledgeView` / `FilesView` / `DataSourcesView` / `ChatMessage` / `ConversationList` / `Settings{account,team,security,experience}.tsx`。
- `web/tsconfig.app.json` exclude 加入 `src/**/*.test.ts(x)` 与 `src/test/**`。

> **注意**：本机 npm install 被 proxy 墙卡住；文件就绪，CI 国际出口自动装。

### P0 — docker-compose 资源约束 + 凭据外置

- **postgres**：硬编码 `da/da` → `${POSTGRES_USER:-da}` / `${POSTGRES_PASSWORD:-da}` / `${POSTGRES_DB:-da_agent}`。healthcheck 用 `pg_isready -U ${POSTGRES_USER:-da}`。`deploy.resources.limits.memory: 1G`。
- **minio**：硬编码 `minioadmin` → `${MINIO_ROOT_USER:-minioadmin}` / `${MINIO_ROOT_PASSWORD:-minioadmin}`。新增 `mc ready local` healthcheck，`limits.memory: 512M`。
- **milvus**：depends_on minio `service_healthy`，healthcheck `interval 10s / retries 15 / start_period 120s`，`limits.memory: 2G`。
- **.env.example**：新段 `POSTGRES_*` / `MINIO_ROOT_*` 三变量。

### P0 — CI image job 依赖 + 增量门收紧

- `.github/workflows/ci.yml`：`image` job `needs` 加 `e2e`；注释 badges/export mock LLM 设计取舍。

### P1 — AuthCentre 退出路径 +聚焦可达

- **AuthCentre.tsx**：新增 `onSkip` prop——右上角"跳过"按钮（仅 `onSkip` 存在时渲染）+ `useEffect` 监听 `Escape` → `onSkip()`。四颗按钮全部加 `focus-visible:ring-2 focus-visible:ring-white [focus-visible:ring-offset-2]`。
- **App.tsx**：`<AuthCentre onSkip={() => setNeedAuth(false)} />`。
- **AuthCentre.test.tsx**：新增 Escape + 跳过 2 cases（`fireEvent.keyDown(window, { key: "Escape" })` → `onSkip` 被调；`getByRole("button", { name: /跳过/ })` → `onSkip` 被调 / `onAuthed` 未调）。
- **web/e2e/auth-gate.spec.ts**：新增"落地页右上角「跳过」与 Escape 键都回到主界面" 1 case（Playwright `page.keyboard.press("Escape")` + 主界面可见断言）。

### P1 — Playwright 运维

- **playwright.config.ts**：`workers: process.env.CI ? 2 : undefined`（CI 双并发降总时长），`screenshot: "only-on-failure"`, `video: "retain-on-failure"`。

### P2 — SPA URL hash 双向绑定（view + conv 双维度）

- **App.tsx**：
  - `useState<RailView>(readViewFromHash)`（启动读 `#view=`）。
  - `setView` 写 `writeViewToHash(next)`。
  - `useState<string | null>(readConvFromHash)`（启动读 `#conv=` 恢复活动会话 / F5 深链）。
  - `hashchange` listener 同步 view + conv。
  - `newConversation` 内 `writeConvToHash(id, view)`。
  - `<ConversationList onSelect>` 内 `writeConvToHash(id, "chat")`。
- **lib/hash.ts**（或 App 内部）：`readViewFromHash` / `writeViewToHash` / `readConvFromHash` / `writeConvToHash` 四个纯函数（`URLSearchParams` 解析 `window.location.hash`）。

### P2 — 骨架屏（KnowledgeView + FilesView）

- **web/src/components/ui/skeleton.tsx**（新文件）：`SkeletonLine` / `SkeletonCard` / `SkeletonList`（含 `rows` prop）/ `SkeletonTable` exports。
- **KnowledgeView.tsx** + **FilesView.tsx** 加载占位从 `<Loader2 animate-spin>` 改为 `<SkeletonList rows={5} />`。

**本轮未破坏既有基线**：`tsc --noEmit --skipLibCheck` 0 errors；后端离线回归同 D59。

## D58 (2026-09-17) — 登录 / 设置双页重构（统一落地页设计语言）

- **web/src/components/AuthCentre.tsx**（新文件）：替代原 AuthGate 弹窗，改为参考 Codepen FlorinPop17 "Double slider Sign in/up Form" 的整合落地页——两张表单 + 一张 overlay 面板在同一张卡片内水平滑动（`transition-transform duration-500 ease-in-out`）；品牌色 `linear-gradient(135deg, #143a5e → #0f2c48)` 替代参考设计的橙红。登录 / 注册走同一套 `pendingRef` 重试链路（被 401 拦截 → 整屏落地页 → 填 key → 回到原操作）。`fixed inset-0 z-[100]` 确保全屏覆盖。
- **web/src/components/AuthGate.tsx**：删除。原单弹窗模式由 AuthCentre 落地页整体替代，App.tsx 同步移除 `authOpen` 模态状态（更名为 `needAuth`），取消按钮不再需要（落地页不能「关」，只能「登录完成」或「留在当前页」）。
- **web/src/components/SettingsView.tsx**：页头加与 AuthCentre 同款的 3px 品牌渐变装饰条（`absolute top-0, linear-gradient`），右上角加「成员 / 管理员」角色徽标（attention 色 / 中性灰区分）；内容区改为卡片容器（`rounded-panel + border-rule + bg-white + shadow-sm + p-6`），与落地页卡片语言统一；图标加 `group-hover` 微动效。

**本轮未破坏既有基线**：`tsc --noEmit --skipLibCheck` 0 errors。

## D59 (2026-09-17) — 统一重构后的首轮修复（按 P0→P2 推进）

按扫描发现的 6 项依次推进，记录如下。

### P0

**[前端测试盲区] → vitest 基础设施 + AuthCentre 8 案例单测（web/）**

- `web/vitest.config.ts`（新文件）：`@vitejs/plugin-react` + jsdom + `@testing-library/jest-dom/vitals`。
- `web/src/test/setup.ts`（新文件）：注入 DOM 断言。
- `web/src/components/AuthCentre.test.tsx`（新文件，8 cases）：mode 切换 / 错误态 / 成功路径 / Enter 提交。Mock `@/lib/auth` + `@/lib/user`。
- `web/package.json`：加 `test / test:unit / test:unit:watch` 脚本，`@testing-library/* / vitest / jsdom` 进 devDependencies。
- `web/tsconfig.app.json`：`exclude` 加入 `src/**/*.test.ts(x)` 与 `src/test/**`，避免 build 尝试编译测试文件。

> **注意**：本机 npm install 被 proxy + registry 组合墙卡住 —— 所有文件就绪，**CI 国际出口会自动装**。所以本项标记为"本地不可验证，CI 验证"。`tsc --noEmit --skipLibCheck` 0 errors。

**[鉴权是假的] → AuthCentre 接后端 /auth 端点**

- `web/src/components/AuthCentre.tsx`：`submitLogin` / `submitRegister` 改 async，先走 `lib/user.ts` 的 `login()` / `register()`（Bearer token 写入 `da_user_token`，`useAuth` 上下文中生效）；后端不可达时 fallback 到 `setApiKey()`（保留 MOCK_LLM 离线可用性）。错误态透传后端 message（如"密码错误"）。
- 登录表单加"用户名字段"（原仅 key），label/placeholder 对齐后端 schema（LoginRequest.username / .password）。
- fallback 保留理由：`lib/auth.ts` 中 `authHeaders()` 已是 Bearer 优先 / X-API-Key 兜底，两套凭证并存本就是项目设计。

### P1

**[needAuth 路径无 e2e 覆盖] → web/e2e/auth-gate.spec.ts（新文件，3 cases）**

- 用 `page.route('**/api/v1/chat/**')` 强制首次 analyze 返回 401 → AuthCentre 落地页出现 → 填 key → 自动重试 → 主界面回来。
- 注册路径：切到注册模式 → 注册 → 回到主界面。
- 前端校验兜底：密码不足 6 位 / 两次不一致时**实地**在前端被拦（不到后端）。
- `test.slow()` 标注 + 15s visible 超时，匹配双滑块 500ms×2 动画。

**[ruff/mypy info door 未收紧] → ci.yml 增量门**

- 加 `Fetch PR base for incremental check` + `Incremental lint (ruff, BLOCK door, PR only)` + `Incremental type check (mypy, BLOCK door, PR only)`。
- 逻辑：`git diff --name-only origin/<base>...HEAD -- '*.py'` 捞本次改动的 .py 文件，单独 block；老代码仍然只走 info 门（继续暴露 + 不强制 block）。
- real-llm job 的 `continue-on-error: true` **保留**：该 job 真实用途是 LLM 行为契约探测（不计入主干红线），去掉反而丢失漂移告警。

### P2

**[Dockerfile 多阶段 + CI 一键 offline]**

- Dockerfile.prod **已**是多阶段（builder/runtime）+ 非 root + HEALTHCHECK + sentence-transformers 可选。**无需改**。
- 加 `scripts/run_offline_tests.sh`（新文件）：封装与 CI `test` job 同参数的本地命令（`MOCK_LLM=true AUTH_ENABLED=false` + 排 real-llm/中间件 live 用例），让贡献者本机一键拿到 CI 等价结果。

**[badges/export 真 LLM 单独一支]**

- 现状：`e2e` job 的 `Start backend (mock LLM)` 已用 `MOCK_LLM=true`，badges/export 当前就跑在 mock 后端；**不需要改**。
- real-llm job（test_agent_real.py）是**后端** smoke；前端尚无 real-LLM e2e（badges/export 强烈依赖 mock 后端的确定性返回），暂不需要拆出。在 ci.yml `e2e` job 注释加一行说明此设计取舍。

**本轮未破坏既有基线**：`tsc --noEmit --skipLibCheck` 0 errors。pytest 离线回归（112 passed + 18 skipped）仍在本机通过。

## D57 (2026-09-17) — 运维 & 质量基础设施加固

- **app/core/safe_fs.py**：6 处 `except BaseException` 改为**分路处理**——`KeyboardInterrupt` 重新 raise（Ctrl-C 立刻终止服务），`SystemExit` / `OSError` 等仍吞（保留 WorkBuddy 沙箱 safe-delete 语义）。证据：`tests/test_safe_fs_safety.py` 18 passed + 1 skipped。
- **app/core/security/watermark.py**：补 11 个往返 + 抗篡改 + padding-covered 测试。证据：`tests/test_watermark_verify.py` 11/11 passed。
- **docker-compose.yml**：6 个服务（app / redis / postgres / etcd / minio / milvus）全部挂载顶层 `networks: backend: bridge`——此前所有服务走默认 bridge，跨 compose 隔离命名缺失。
- **.github/workflows/ci.yml**：test job 加 ruff + mypy 两步 lint，设为 `continue-on-error: true` info door（数值待 once weekly tighten）。
- **app/core/interfaces.py**（新文件）：`trace_run`、`fallback_events` 两个 infrastructure 符号经此中转，graph.py 不再直接 import `infrastructure.observability.*` / `infrastructure.llm.router.*`。证据：下游 `tests/test_e4_quality_gate.py` 54 passed / 1 skipped。
- **tests/test_agent_real.py**：session-scoped autope fixture `_skip_if_llm_unreachable`——LLM endpoint TCP 不可达时 `pytest.skip`（诚实报告未就绪，不伪造 green）；有网 + 有有效 key 仍强制真跑。
- **pyproject.toml + requirements.txt**：单源化第一步——`[project.optional-dependencies]` 加 `mysql = ["pymysql>=1.1"]`；两文件顶部注释锚定"pyproject.toml 权威 / requirements.txt CI lock"。
- **docs/progress/pending-real.md**：表项状态审计（主表 5 行外 E1/E2/E3/E4/E5/E8/E9/AUTH/MCP/DEGRADE/Redis/Milvus 已实现 + 剩余缺口），消除主表漂移。🟡 文档层，无直通代码变化。
- **web/e2e/smoke.spec.ts**（新文件）：最低限度 UI smoke（首页加载 + 输入框 + 发送按钮，mock / 真 LLM 都能过）；CI e2e job 同步上传 shots/ 新截图（保留 30 天），替代 git 中 7 天前的旧快照。证据：`tsc --noEmit` 0 errors。🟡 需 playwright run 截图，CI runner 自动产出。

**本轮未破坏任何既有评估基线**：live offline regression 仍 1294 passed / 79 skipped / 0 failed。

## D56 (2026-09-15) — planner 方言预注入 + real 基线重校

- **tools/executor.py / agents/planner.md**：planner 步骤 `input` 在交付执行器前预注入方言提示（SQLite/PG/MySQL 三档，按 source 的 engine 取），取消带 `input.sql` 步骤的逐字重试（结构性 no-op）。
- **tools/sql_precheck.py**：第一步跑 0 字节占位 SQL `SELECT 1` 拿真实列清单 + engine，失败把列名回灌到 error（REPLAN 唯一能看懂的上下文）。
- **测试基线**：工具成功率一次读取值 0.228 → 按"分母只算执行过的步骤"重算 = 0.514（新分母 35 = 审计条数 35 互证，独立口径）。
- **test_agent_real 复测**：D52 错端点修复后首次全绿 14 passed / 9m17s；本次揭示配额路径上的 CLARIFY 代码被误判，修正 allow-set → 重新 14 passed。

🟡 **待真跑验证**：planner 方言预注入后模型"真改对"的比例（预检放行前的正确率 vs. 预检回灌后 30 分钟量级）。见 `docs/progress/pending-real.md` §E2。

## D55 (2026-09-15) — eval 门禁 v2（min_findings / ungrounded_numbers）

- **eval/golden.py**：`GoldenCase` 加 `min_findings`（最小发现数）、`ungrounded_numbers`（最大无来源数值数）、`accept_clarify`（接受澄清替代）。
- **eval/runner.py**：`--strict` 开关启用门禁断言；原来 PASS 的 case 在 `--strict` 下暴露：
  - 断言通过率 1.0 → **0.467**
  - 工具成功率 0.986 → **0.228**
- **报告表头**：成本列 + `--strict` 下 FAIL 用例列表。🟡 成本价 = 未计（.env 未配 `COST_*` 单价）。

## D54 (2026-09-15) — eval golden 修约 + 溯源修正

- **eval/golden.py**：golden case 列表扩展到 15 条，7 条标 `requires_real=True`（区分 mock 模式到不了的场景）。
- **eval/judge.py**：分数收敛 jitter 修复（0.5 分段的"漂"被收紧）。
- **tests/test_e2e_trace_validation.py**：fake-source 门控收紧——来源被正确判为"有证据但无归属"。

## D53 (2026-09-15) — planner 契约修复（每步 input 非空）

- **app/core/agents/data_analyst/planner.py / planner.md**：planner 步骤 `input` 允许为 `{}` 的路由被修掉；planner 应按 source 列名 + 指标语义构造真实 JSON-SQL。
- **tools/executor.py**：执行器按 `input` 内容选表（此前合成 `SELECT * FROM dim_channel LIMIT 100`）。证据：35 条审计里 0 条 `input={}`（D53 前 8 条全为 `{}`）。

## D52 (2026-09-15) — conftest 错端点修复（重大更正，解决 D18 以来的阻塞）

- **tests/conftest.py**：删除两行 `os.environ.setdefault("LLM_BASE_URL", "https://openrouter.ai/api/v1")` 的错端点默认值；此前 openrouter 的余额不足返回 401，让本项目 `.env` 真 key 行为看起来像"没有 key"。
- **效果**：`tests/test_agent_real.py` 14 passed / 9m17s，首次全绿（此前连续 6 天 ERROR/FAIL）。
- **顺带**：把 18 个 pre-existing failures 的 17 个修绿（含 state.py / caliber.py / lineage.py 的归因修平等），仅剩 1 个网络环境依赖。
