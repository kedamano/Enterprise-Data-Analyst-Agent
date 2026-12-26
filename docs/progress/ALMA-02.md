# ALMA-02 参考 Alma 的协作与治理能力

日期：2026-12-26

## 参考

GitHub: `yetone/alma`

- `docs/lead.md` — Lead 只编排不干活，按 needs you / finished / running 汇总
- `docs/legion.md` — 角色分工（Commander / Engineer / Reviewer / Scout）与编队（relay / pincer / race / cover）
- `docs/rearview-design.md` — 封闭词表、诚实回执 `✓ / ! / ?`、双栏账本、只导出公开列
- `docs/swarm.md` — 共享帖子、`@成员`、`#频道`、`[done]`、stall monitor
- `docs/plugin-system-design.md` — manifest、插件类型/来源、PluginContext
- `docs/team-workspace-design.md` — 成员身份与提交协议

## 落地

### 1. 分析主管 Lead

- `app/core/lead/lead_service.py`：`Lead` / `LeadThread` / `LeadStore`
- 目标拆解为 3–5 个线程（显式列表优先，否则按趋势/结构/异常/结论四个角度）
- 线程状态映射：`needs_you` / `review` / `done` / `running` / `todo`
- 汇总 digest 按「需要你确认 / 已完成 / 进行中」分组
- API：`/api/v1/leads`，前端 `LeadView`（`#view=leads`）

### 2. 审查官 Reviewer

- `app/core/reviewer/reviewer.py`：`ReviewRecord` / `ReviewStore` / `evaluate_report`
- 检查：无错误、报告非空、可验证证据、数据来源/口径、明确结论、统计严谨性
- 不通过：卡片回到 `doing`，`needs_you=true`，附具体问题
- 任务板新增 `formation`（relay / pincer / race / cover）与 `review_mode`（none / final / step）
- API：`/api/v1/reviews`，前端任务板显示审查结果与「审查报告」按钮

### 3. 运行足迹 Rearview

- `app/core/rearview/ledger.py`：`Footprint` / `RearviewStore`
- 封闭词表 `WAYPOINTS`，词表外 fail-closed 丢弃
- 诚实回执：`✓` 完成 / `!` 失败 / `?` 无可靠回执
- 只存 `id / at / chain / mark / kind / thread_id / session_id`，不存提示词、SQL、结果
- 公开导出只含 `id / at / chain / mark`；冻结快照写入本地文件，无上传通道
- 任务板运行、审查、插件调用、协作、团队提交会自动记录足迹
- API：`/api/v1/rearview`，前端 `RearviewView`（`#view=rearview`）

### 4. 协作板 Swarm

- `app/core/swarm/swarm.py`：`Swarm` / `SwarmMember` / `SwarmChannel` / `SwarmPost` / `SwarmStore`
- 共享帖子、`@成员` 唤醒、`@all`、`@you`、`#频道` 引用、`[done]` 标记
- stall monitor：无 worker 工作且超过 `idle_seconds` 时向 coordinator 发 `stall`，10 分钟内不重复、最多 3 次
- API：`/api/v1/swarms`，前端 `SwarmView`（`#view=swarms`）

### 5. 分析插件 Plugin System

- `app/core/plugins/plugin_system.py`：`PluginManifest` / `PluginContext` / `PluginStore`
- 内置：SQLite 连接器、诊断 Skill、预测 Skill、ECharts 图表包、行业口径包
- 本地插件 manifest 安装、启用/停用、卸载；窄执行路径 `invoke`
- API：`/api/v1/plugins`，前端 `PluginsView`（`#view=plugins`）

### 6. 团队工作区 Team Workspace

- `app/core/team/workspace.py`：`TeamWorkspace` / `TeamMember` / `Submission` / `TeamStore`
- 成员角色 owner / editor / viewer；至少保留一个 owner
- 提交协议：analysis / semantic / report / feedback → pending → accepted / rejected
- API：`/api/v1/team`，前端 `TeamView`（`#view=team`）

## 验证

- 后端：`tests/test_alma_features.py` + `tests/test_analysis_boards.py` + `tests/test_p0_analyst_loop.py` 共 **24 passed**
- 前端：`AlmaViews.test.tsx`、`BoardView.test.tsx`、`AssumptionLedger.test.tsx`、`PlanEditor.test.tsx` 共 **14 passed**
- `cd web && npm run build` 通过
- 本地后端重启后，`/api/v1/leads`、`/api/v1/plugins`、`/api/v1/swarms`、`/api/v1/team/workspaces`、`/api/v1/rearview/stats`、`/api/v1/boards` 均返回 200
