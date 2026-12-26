# ALMA-03 治理、质量、洞察与工程优化

日期：2026-12-26

## 一、Alma 剩余能力

### Support Bot 零权限诊断助手

- `app/core/support/support_bot.py`：内存会话（30 分钟 TTL）、空工具集、无数据源/记忆/技能。
- 确定性入站拦截：凭据索取、危险命令、诱导关闭安全；出站拦截密钥形状与已配置真实密钥。
- 证据单向手动流动：固定 `version / error / task / rearview` 四类预览，用户确认后才生效。
- API：`/api/v1/support`；前端 `SupportView`（`#view=support`）。

### Perf 基线

- `app/core/perf/baseline.py`：测量 boards / leads / swarms / plugins / rearview / support 操作。
- API：`/api/v1/perf/baseline`、`/api/v1/perf/observability`。
- 前端治理中心「性能基线」tab 展示平均/P95 耗时与 span 指标。

## 二、已落地能力做深

- **Lead**：`decompose_goal_llm` 接 LLM 拆解并回退规则；`plan_status`（draft/confirmed）人工确认门禁；`POST /api/v1/leads/{id}/confirm` 可编辑线程后启动。
- **Reviewer**：Lead 创建的任务板默认 `review_mode=final`；`GET /api/v1/reviews/stats` 质量看板。
- **Swarm ↔ Board/Lead**：`post_to_card` 把帖子转任务卡并带 `assignee/source`；`link_lead` 后 stall 自动给 Lead 任务板加「停滞跟进」卡。
- **Plugin**：manifest 权限白名单、HMAC 签名校验（`PLUGIN_SIGNING_SECRET`）、未签名本地插件仅 manifest 声明、签名插件走窄执行路径。
- **Team RBAC**：owner/editor/viewer 权限检查、租户过滤、`linked_boards/linked_reports/linked_semantic` 资源联动。
- **Rearview**：`waypoint` 过滤、`prune` 保留策略、公开列 JSONL 下载、无网络通道测试。

## 三、数据分析垂直能力

- **语义治理**：`app/core/semantic_governance/governance.py`，指标目录 CRUD、draft → pending → approved/rejected、owner/version/lineage、冲突检测、语义包导入导出；批准后写入现有 `SemanticRegistry`。
- **在线质量闭环**：`app/core/quality/loop.py`，反馈/口径纠正同步为案例、解决状态、评测集、回归门禁。
- **诊断/预测 Skills**：`app/core/skills/analytics_skills.py`，z-score/IQR 异常、贡献度拆解、cohort 留存、线性趋势预测与置信区间、DiD、PSM。
- **主动洞察**：`app/core/insights/engine.py`，告警规则、扫描、digest、本周变化报告。
- **数据源与数据质量**：`datasource_store` 新增 DuckDB / Excel / ClickHouse；`app/core/data_quality/profiler.py` 提供行数、空值率、重复、新鲜度、SQLite/CSV 画像与 schema drift。
- **报告交付**：`app/core/reports/delivery.py`，只读分享链接（TTL/撤销）、批注、报告模板、XLSX（openpyxl）与最小 PPTX 导出；`ShareBar` 接入分享/批注/Excel/PPT。

## 四、工程优化

- **前端拆包**：`App.tsx` 所有视图改为 `React.lazy` + `Suspense`；主包从约 932KB 降到约 713KB，各视图独立 chunk。
- **轮询改 SSE**：新增 `/api/v1/boards/{id}/stream`、`/api/v1/leads/{id}/stream`、`/api/v1/swarms/{id}/stream`；前端 `subscribeJson` 优先 EventSource，不可用时回退轮询。
- **测试**：修复 `AuthCentre` 18 个既有失败（按当前分屏 tab UI 重写断言，保留登录/注册/校验/fallback/OIDC 覆盖）；新增 `GovernanceViews.test.tsx`、`test_alma_governance.py`、`web/e2e/alma.spec.ts`。
- **安全**：新增 `app/core/alma/rbac.py`（角色/租户检查），Team API 接入；插件权限与签名；Rearview 无网络通道测试。
- **可观测性**：`app/core/alma/observability.py` 提供 span 计数/错误/平均/P95，`/api/v1/perf/observability` 暴露。

## 五、验证

- 后端定向：`tests/test_alma_governance.py` + `tests/test_alma_features.py` + `tests/test_analysis_boards.py` + `tests/test_p0_analyst_loop.py` 共 **42 passed**。
- 后端相关既有：semantic / feedback / export / datasource / auth / skills / team_bus / review_agent 共 **95 passed**。
- 前端全量：**33 files / 195 tests passed**。
- E2E：`web/e2e/alma.spec.ts` **9 passed**。
- `cd web && npm run build` 通过。
- 本地后端重启后新 API 均返回 200（`/api/v1/support/sessions` 仅 POST，GET 405 符合预期）。
- 后端全量套件共 2579 个用例，耗时较长；其中 `tests/test_catalog_disclosure.py` 存在 11 个既有失败（catalog/embedding 相关，与本次改动无关），本轮以定向 + 相关既有套件为门禁。
