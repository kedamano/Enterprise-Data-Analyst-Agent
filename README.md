<p align="center" width="100%">
<img src="web/public/logo.svg" alt="Enterprise Data Analyst Agent" style="width: 40%; min-width: 260px; display: block; margin: auto;">
</p>

<p align="center" width="100%">
<a href="https://github.com/kedamano/Enterprise-Data-Analyst-Agent"><img src="https://img.shields.io/github/stars/kedamano/Enterprise-Data-Analyst-Agent?style=social&label=Code+Stars" alt="stars"/></a>
</p>

# Enterprise Data Analyst Agent: Agentic Harness for Enterprise Data Analysis

[![Python](https://img.shields.io/badge/Python-3.13%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=white)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5%2B-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Vite](https://img.shields.io/badge/Vite-6%2B-646CFF?logo=vite&logoColor=white)](https://vite.dev/)
[![Offline Tests](https://img.shields.io/badge/offline_tests-100%2B-green)](#-tests--evaluation)
[![Real LLM Eval](https://img.shields.io/badge/real_llm_eval-converged-brightgreen)](#-real-llm-evaluation)

**Enterprise Data Analyst Agent** is an agentic harness for enterprise-grade data analysis. It turns business questions into **traceable, verifiable, and deliverable** analytical results, supporting:

- 🛠 **Model-driven agent loop**: The LLM decides the next step and calls tools autonomously — no hard-coded pipeline. Tool registry, hooks, goal judge, and sub-agent delegation are all pluggable.
- 🔍 **Evidence-grounded analysis**: Every numeric claim is traced back along `claim → sql_id → SQL → row samples` via a three-layer grounding engine (direct match, unit conversion, in-step derivation).
- 📊 **Enterprise guardrails**: Acceptance gate, caliber registry, read-only SQL with AST guards, sandboxed Python, RBAC, audit, DLP redaction, and HITL confirmation — all fail-closed by design.
- 📦 **Deliverable reports**: Structured visualization reports (ECharts / Recharts), evidence export (ZIP / PDF), knowledge base, skills, and MCP integrations — all open and extensible.

<h2 align="center">Welcome to Your Enterprise Data Analysis Console</h2>

<p align="center">
  <strong>DA Console</strong> brings autonomous analysis, grounding, and governance to your browser.<br>
  Bring your data source and questions, and let the agent do the rest — with receipts.
</p>

<p align="center">
  <a href="http://127.0.0.1:8000/ui"><img src="https://img.shields.io/badge/Try%20DA%20Console-087F8C?style=for-the-badge" alt="Try DA Console" height="32"></a>
</p>

---

## 🔥 News

- **[2026.12]**: **DA Console UI 重构 + P0 分析闭环 + Alma 式协作与治理** — 可折叠标签侧栏、统一页面壳与报告/计划/假设账本；语义口径可解释/可纠正、点踩与口径纠正可回流评测、分析计划可编辑后通过 `plan_override` 重跑；新增 Alma 式四列分析任务板、分析主管（Lead）、审查官（Reviewer）、运行足迹（Rearview）、协作板（Swarm）、分析插件（Plugin System）与团队工作区（Team Workspace）。
- **[2026.12]**: **Alma 治理与优化** — 零权限支持助手（Support Bot）、治理中心（语义治理 / 质量闭环 / 主动洞察 / 数据质量 / 性能基线）、诊断与预测 Skills、报告分享/批注/XLSX/PPTX、Lead LLM 拆解与人工确认、Swarm↔Board/Lead 联动、插件签名与权限、Team RBAC/租户隔离、Rearview 保留策略；前端视图懒加载、任务板/主管/协作板 SSE、AuthCentre 测试修复。
- **[2026.12]**: **Alma P0/P1/P2 收口** — 本地状态统一迁 SQLite（旧 JSON 自动导入备份）；全部 Alma API 接入 RBAC/租户隔离/审计；DuckDB / Excel / ClickHouse 真实执行适配器；主动洞察调度与 in-app/webhook/SMTP 通知；质量闭环接评测 Runner；语义治理版本历史/回滚/SQL 校验/影响面；签名插件子进程沙箱；报告版本/diff/HTML/CSV/多页 PPTX；OTel span 导出；团队活动流/评论/分配/在线状态与 SSE。
- **[2026.12]**: **Harness 2.0** — the model-driven loop now runs on the full analyst methodology (`system.md` + `loop.md`), executes independent tool calls in parallel, compacts/archives long tool history with `read_archive` read-back, tracks long tasks with `update_todo`, loads skills progressively with `load_skill`, delegates isolated sub-tasks with `delegate_task`, and runs an independent Goal Judge before delivery. The console shows the live todo checklist.
- **[2026.12]**: DeepAnalyze-inspired tools landed — `data_prep` (autonomous data preparation) and `parse_semi_structured` (JSON / XML / YAML → tables), plus PDF report export (`weasyprint` / `xhtml2pdf` dual backends).
- **[2026.12]**: Model-driven **agent loop** is now the default entry — the LLM picks the next tool each step; the fixed six-node pipeline remains as a compatible fallback.
- **[2026.12]**: **Tool registry + hook system** shipped. Adding a tool is a one-line registration; audit, DLP, and large-output trimming now live behind hook points instead of hard-coded nodes.
- **[2026.12]**: **Goal judge** and **sub-agent delegation** released — an independent judge reviews "should we stop" to fight early-stopping, and experts run in isolated contexts.
- **[2026.12]**: Real-LLM evaluation converged: **FINISH 0.923, assertion pass 0.808, tool success 0.963, grounding coverage 0.959** over a 26-scenario suite.
- **[2026.12]**: **how-agentic 能力层集成 (Phases 1-7)** — 运行循环轨迹持久化、`ToolRegistry`/`VersionedStore`/`RunTrajectory`、上下文工程（必选内容保护、压缩回读归档、KV/前缀缓存复用）、跨会话记忆（双时间维度、四类记忆、提取确认、撤回标记）、多智能体协作（Handoff 状态机、依赖图调度、检查修订循环）、自进化（Reflexion/ACE/SkillOpt/Meta-Harness）、Agent Infra 沙盒（沙盒生命周期、三态恢复、持久化预算、Fencing Token、可观测性）。全部以 fail-open 增量方式叠加，不改现有核心逻辑。

## 🖥 Demo

### DA Console (WebUI)

<p align="center" width="100%">
Ask a business question; the agent plans, queries, analyzes, and delivers a grounded report.
</p>

<p align="center">
  <img src="docs/assets/screenshots/01-welcome.png" alt="DA Console 工作台首页：可折叠标签侧栏、能力卡、快速入口与示例问题" width="100%" />
</p>

**工作台首页** — 可折叠标签侧栏、能力卡、真实资产入口与示例问题；底部是支持附件、技能注入和快捷键的输入区。

<table>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/02-analysis-report.png" alt="分析报告、口径与假设账本" />
      <br />
      <sub><b>口径与假设账本</b> — 展示命中指标、单位/粒度/期间、维护人与版本，可内联纠正口径。</sub>
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/03-plan-editor.png" alt="可编辑分析计划" />
      <br />
      <sub><b>可编辑分析计划</b> — 修改步骤目标/工具、增删步骤后按新计划重跑。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/04-datasources.png" alt="数据源管理页" />
      <br />
      <sub><b>数据源</b> — 只读接入业务数据库，统一页头、卡片与空态。</sub>
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/05-knowledge.png" alt="知识库管理页" />
      <br />
      <sub><b>知识库</b> — 指标口径、业务规则与文档入库，供智能体检索取证。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/06-analytics.png" alt="分析控制台" />
      <br />
      <sub><b>分析控制台</b> — 运行统计、阶段耗时、工具调用分布与最近运行。</sub>
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/07-boards.png" alt="分析任务板" />
      <br />
      <sub><b>分析任务板</b> — Alma 式四列看板：待办 / 进行中 / 待验收 / 完成，支持自动排队与人工验收。</sub>
    </td>
  </tr>
</table>

> 截图来自本地 mock 模型 + 示例 SQLite 数据源；真实模型与数据源接入后界面一致。

- Clone this repo, configure any OpenAI-compatible endpoint, and run:
    ```bash
    uvicorn app.main:app --host 127.0.0.1 --port 8000
    ```
- Open the console at <http://127.0.0.1:8000/ui> — no separate frontend build needed for the bundled UI.

### Run Timeline (Live Execution)

<p align="center" width="100%">
Every tool call streams live: schema discovery → SQL → Python analysis → report.
</p>

### Structured Visualization Report

<p align="center" width="100%">
Reports carry chart specs, evidence tables, and claim-level grounding — not just Markdown.
</p>

> [!TIP]
>
> Clone this repository to deploy your own enterprise data analyst locally — any OpenAI-compatible LLM endpoint works, no closed-source API required.

## 🚀 Quick Start

### 1. Requirements

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
python scripts/generate_sample.py
python scripts/generate_analyst_sample.py
python scripts/seed_mcp_and_skills.py
```

### 2. Configure the LLM

```bash
cp .env.example .env
```

```dotenv
LLM_API_KEY=your-key
LLM_BASE_URL=https://your-openai-compatible-endpoint/v1
LLM_MODEL=your-model
```

Any OpenAI-compatible endpoint works (vLLM, OpenRouter, local inference gateways, etc.).

### 3. Launch

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/ui>.

### 4. Frontend Development

```bash
cd web
npm install
npm run dev
npm run build
npm run test
```

### 5. Offline Demo (No API Key)

```bash
python tests/run_demo.py
```

## 🧠 How It Works

### Model-Driven Agent Loop

The main entry is `app/core/agents/data_analyst/agent_loop.py`. Instead of a fixed pipeline, the model chooses the next step inside a loop:

```text
while not finished:
    model sees  system prompt + task context + available tools + intermediate results
    model emits the next action
    harness validates the action, calls the tool, observes the result
    harness checks the stop condition (goal judge / reflection / convergence)
```

Core constraints:

- Tool calls: `complete_with_tools` + `TOOL_REGISTRY`
- Stop decisions: `goal_judge` / reflection / tail-convergence checks
- Failure recovery: `best_effort_report`, re-planning, context compaction
- Runaway guards: iteration caps, wall-clock caps, repeat guards, unnamed-call breakers

### Tool Registry & Hooks

Tools and cross-cutting concerns are no longer scattered across nodes:

- `app/core/harness/tool_registry.py` — declarative registry; adding a tool is a one-line change
- `app/core/harness/hooks.py` — hook events for audit, DLP, large-output trimming, etc.
- `app/core/agents/data_analyst/goal_judge.py` — independent stop judge
- `app/core/agents/data_analyst/subagent.py` — sub-agent delegation with isolated context

### Harness 2.0 (Claude Code / Alma-inspired)

`app/core/harness/loop_runtime.py` turns the loop from a thin tool dispatcher into a
full analysis harness:

| Capability | What changed |
|---|---|
| **Real analyst prompt** | The loop now runs on `system.md` + `loop.md` + security clause, plus compact context, selected skills, todo list and cross-session memory. It no longer relies on a one-paragraph instruction. |
| **Parallel tool calls** | Independent data tools returned in one model turn run concurrently (`ThreadPoolExecutor`), while orchestration/control tools stay ordered and results are persisted in model order. |
| **Context compaction + archive** | Old/large tool results become compact digests; full payloads are archived by content hash and can be read back with `read_archive`. Compaction is disclosed in the prompt and metadata. |
| **Todo tracking** | `update_todo` maintains a visible checklist; plans seed it automatically. The console renders the live checklist above the report. |
| **Progressive skills** | The system prompt lists available skills; `load_skill` loads a skill body on demand, avoiding full-catalog prompt bloat. |
| **Isolated delegation** | `delegate_task` exposes the sub-agent runtime as a loop tool, with a focused brief and evidence slice. |
| **Goal Judge gate** | When enabled, an independent judge reviews goal coverage before `submit_report`; an unsatisfied verdict adds one bounded evidence round with explicit next objectives. |
| **Structured delivery** | `submit_report` accepts optional `key_findings`, `limitations` and `confidence`, folded into `state.analysis` for grounding and the acceptance gate. |

### Alma 式协作与治理

参考 [yetone/alma](https://github.com/yetone/alma) 的 `docs/`，把多智能体协作、质量审查与运行审计落到数据分析场景：

| 能力 | 模块 | 说明 |
|---|---|---|
| **分析任务板** | `app/core/boards/analysis_board.py` | 四列看板（待办 / 进行中 / 待验收 / 完成），自动排队、并行数、人工验收、CLARIFY 待确认 |
| **分析主管 Lead** | `app/core/lead/lead_service.py` | 只拆目标、编排线程、汇总汇报，不直接查数；按 needs you / finished / running 生成 digest |
| **审查官 Reviewer** | `app/core/reviewer/reviewer.py` | 独立审查证据、溯源、结论与统计严谨性；不通过打回 doing 并附问题；支持 relay / pincer / race / cover 编队 |
| **运行足迹 Rearview** | `app/core/rearview/ledger.py` | 封闭词表 + 诚实回执 `✓ / ! / ?`；只存链与标记，不存提示词/结果；导出仅公开列，无上传通道 |
| **协作板 Swarm** | `app/core/swarm/swarm.py` | 共享帖子、`@成员` 唤醒、`#频道`、`[done]` 标记、停滞监控（stall monitor） |
| **分析插件 Plugin System** | `app/core/plugins/plugin_system.py`、`sandbox.py` | manifest 注册、启用/停用、权限白名单、HMAC 签名；签名本地插件在 `python -I` 子进程沙箱执行（拦截网络/子进程/越界写入） |
| **团队工作区 Team Workspace** | `app/core/team/workspace.py` | 成员角色（owner/editor/viewer）、租户隔离、提交协议、活动流、评论、负责人分配、在线心跳与 SSE 实时刷新 |
| **零权限支持助手 Support Bot** | `app/core/support/support_bot.py` | 空工具集、30 分钟内存会话、确定性入站/出站拦截、证据手动确认 |
| **治理中心 Governance** | `app/core/semantic_governance/`、`quality/`、`insights/`、`data_quality/`、`perf/` | 指标目录审批/血缘/冲突/版本/回滚/SQL 校验/影响面、反馈→评测集→回归门禁（接 eval runner）、告警规则/调度/通知/周报、数据画像/schema drift、性能基线与 OTel span |
| **诊断/预测 Skills** | `app/core/skills/analytics_skills.py` | 异常检测（z-score/IQR）、贡献度拆解、cohort 留存、趋势预测与置信区间、DiD、PSM |
| **报告交付** | `app/core/reports/delivery.py` | 只读分享链接、批注、报告模板、版本历史/diff、XLSX/CSV/HTML/多页 PPTX 导出 |

前端侧栏新增「分析主管」「治理中心」「协作板」「团队工作区」「分析插件」「运行足迹」「支持助手」入口，对应 `#view=leads` / `#view=governance` / `#view=swarms` / `#view=team` / `#view=plugins` / `#view=rearview` / `#view=support`。

### Enterprise Guardrails

This is what separates the project from a generic chat agent:

| Guardrail | What it does |
|---|---|
| **Grounding** | `app/core/grounding.py` three-layer match: direct, unit conversion, in-step derivation. Fabricated or cross-step stitched values are rejected |
| **Acceptance gate** | `acceptance_gate.py` + reflection link; calibrated false-positive rate decides disclose vs. BLOCK |
| **Caliber registry** | `caliber.py` / `caliber_registry.py` unify business metrics and block caliber mismatches |
| **SQL safety** | `sql_tool.py`, `sql_precheck.py`, `sql_ast_guard.py`: read-only, single statement, AST guard, dialect pre-check |
| **Python sandbox** | AST pre-scan + subprocess isolation + timeouts |
| **Data permissions** | Users, tenants, table/column/row-level permissions, quotas |
| **DLP & redaction** | Sensitive columns never enter the LLM context; deliverables keep originals with watermarks |
| **Audit & HITL** | Full audit trail; high-risk actions need a second confirmation, fail-closed |
| **Observability** | `/metrics`, traces, request timing, cost and token budgets |

### Capability Integrations

- **MCP** — `app/core/integrations/mcp_client/` manages external MCP servers; presets in `data/mcp_servers.json` include read-only DBHub SQLite, DuckDB, Excel MCP (plus optional fetch / AntV chart, disabled by default)
- **Skills** — `app/core/skills/store.py` supports `SKILL.md` folders and zip imports; presets in `data/skills/` include Anthropic `xlsx/pdf/docx/pptx` and data-science/database/statistics skills
- **Re-seed presets** — `python scripts/seed_mcp_and_skills.py` (idempotent; see `docs/progress/mcp-skills-presets.md`)
- **Knowledge base** — BM25 + vector hybrid retrieval, optional rerank, multi-hop splitting, query rewrite, low-confidence fallback
- **File library** — directory tree, upload, preview, download, search, path-escape interception
- **DeepAnalyze tools** — `data_prep` (data preparation) and `parse_semi_structured` (semi-structured → tables), adapted from DeepAnalyze's pipeline

### how-agentic 能力层集成 (Phases 1-7)

DAA 叠加了 [how-agentic](https://github.com/kedamano/how-agentic) 9 张能力文件的完整能力层，全部以 fail-open 增量方式加载，不改现有核心逻辑：

| 阶段 | 模块 | 核心能力 | 文件 |
|------|------|----------|------|
| 1 | Agent Loop | 运行轨迹持久化、`finish_reason` 校验、所有返回路径 best-effort 交付 | `app/core/agents/data_analyst/agent_loop.py` |
| 2 | 工具接入与 Harness | `ToolRegistry` 统一执行流水线、MCP 双阶段接入、`VersionedStore` TOCTOU 安全原子替换、`RunTrajectory` 轨迹保存 | `app/core/harness/capability.py` |
| 3 | 上下文工程 | 必选内容保护（超预算抛 `InputTooLong`）、压缩回读归档（内容哈希 key）、KV/前缀缓存复用验证 | `app/core/context_engineering.py` |
| 4 | 跨会话记忆 | 双时间维度 `valid_from`/`received_on`、`current`/`latest_revision` 分离、四类记忆、`store.decide` 提取确认、撤回标记非物理删除 | `app/core/memory/dual_time_memory.py` |
| 5 | 多智能体协作 | 委派式三层（共同背景同步）、`HandoffMachine` 原子更新路由、`DependencyGraphScheduler` 原子领取、`RevisionLoop` 硬上限+达标退出 | `app/core/multiagent/collaboration.py` |
| 6 | 自进化智能体 | `ReflexionLoop` 反思循环、`ACEExperienceStore` 经验增量、`SkillOpt` 有界编辑+双集验证、`MetaHarness` 独立验收器（严禁篡改评价逻辑） | `app/core/self_evolving/evolution.py` |
| 7 | Agent Infra 沙盒 | 沙盒生命周期（容器+工作卷）、三态中断恢复、持久化预算（事务原子扣减，未确认不自动退回）、`FencingToken`、`SpanTrace` 可观测性 | `app/core/infra/sandbox.py` |

设计约束：增量不破坏、fail-open、零跨请求业务状态。不适用能力：`embodied-vla-agent`（需物理形态/GPU/SAPIEN）、`agentic-rl-training`（需 GPU+verl）。

### Visualization Reports

Reports are more than Markdown:


Reports are more than Markdown:

- Charts are generated from real query results after the report is finalized
- `GET /api/v1/analyze/report/viz` returns structured visualization payloads
- Frontend renders interactively with ECharts / Recharts
- Export ZIP: report + SQL + data + grounding + manifest
- Export PDF: `format=pdf` with `weasyprint` / `xhtml2pdf` dual backends

## 🏗 Architecture

```text
web/ React 19 + TypeScript + Vite
        │
        ▼
app/api/routes/ FastAPI
        │
        ▼
app/core/agents/data_analyst/
  ├── agent_loop.py        model-driven agent loop
  ├── graph.py             compatibility assembly layer
  ├── nodes.py             fixed-pipeline compat nodes
  ├── goal_judge.py        independent stop judge
  ├── subagent.py          sub-agent delegation
  ├── acceptance_gate.py   acceptance gate
  ├── caliber.py           caliber registry
  ├── report_viz.py        structured visualization reports
  └── sources.py           data sources and evidence
        │
        ▼
app/core/harness/
  ├── tool_registry.py     declarative tool registry
  ├── hooks.py             hook system
  └── capability.py        # ToolRegistry / VersionedStore / RunTrajectory / MCP dual-stage access (how-agentic Phase 2)
        │
        ▼
app/core/tools/
  ├── sql_tool.py                read-only SQL
  ├── python_tool.py             Python sandbox
  ├── viz_tool.py                visualization
  ├── data_prep_tool.py          data preparation (DeepAnalyze-inspired)
  └── parse_structured_tool.py   semi-structured parsing (DeepAnalyze-inspired)
        │
        ▼
app/core/grounding.py      numeric grounding
app/core/security/         permissions / DLP / audit / HITL
app/core/integrations/     MCP
app/core/skills/           skills
app/core/filestore.py      file library
app/infrastructure/        LLM / vectorstore / cache / db / observability
```

### Agent Loop vs. Fixed Pipeline

- `AGENT_LOOP_ENABLED=true` — model-driven loop decides the next tool (default)
- `AGENT_LOOP_ENABLED=false` — fall back to the fixed six-node pipeline
- New capabilities ship behind flags, off by default, rolled out gradually

## 📊 Real LLM Evaluation

Latest full real-LLM run (`qoder/auto`, 26 merged scenarios):

| Metric | Result |
|---|---:|
| FINISH rate | 0.923 |
| Assertion pass | 0.808 |
| Tool success | 0.963 |
| Grounding coverage | 0.959 |
| Traced claims | 932 / 972 |
| Suspected hallucination | 0.0412 |
| Avg. duration | 68.128s |

Key single cases:

| Scenario | FINISH | Assertions | Avg. duration | Result |
|---|---:|---:|---:|---|
| `q_revenue_diag` | 1.0 | 1.0 | 775.254s | strict gate PASS |
| `q_category_orders` | 1.0 | 1.0 | 677.805s | grounding coverage 1.0 |

Full evaluation artifacts:

- `docs/progress/eval-dsh-qoder-auto-analyst-all26-merged.md`
- `docs/progress/eval-dsh-qoder-auto-analyst-q9.md`
- `docs/progress/eval-dsh-qoder-auto-analyst-r7.md`
- `docs/progress/eval-final-q-revenue-diag.json`

## 🔌 API & Harness Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/health` | Health, LLM degradation status, data sources |
| `POST` | `/api/v1/chat/analyze/stream` | SSE streaming analysis |
| `GET` | `/api/v1/analyze/report/viz` | Structured visualization report |
| `GET` | `/api/v1/harness/tools` | Tool registry |
| `GET` | `/api/v1/harness/hooks` | Hook system |
| `POST` | `/api/v1/harness/goal-judge` | Independent goal judge |
| `POST` | `/api/v1/harness/subagents/run` | Run a sub-agent |
| `POST` | `/api/v1/harness/subagents/delegate` | Delegate to a sub-agent |

Full routes live in `app/api/routes/`.

## ⚙ Configuration Flags

Selected flags from `app/config.py`:

| Flag | Default | Description |
|---|---|---|
| `AGENT_LOOP_ENABLED` | `true` | Model-driven agent loop |
| `AGENT_LOOP_PARALLEL_TOOLS_ENABLED` | `true` | Run independent tool calls from one turn concurrently |
| `AGENT_LOOP_CONTEXT_COMPACT_ENABLED` | `true` | Compact/archive long tool history with `read_archive` |
| `AGENT_LOOP_TODO_ENABLED` | `true` | Todo checklist (`update_todo`) for long analyses |
| `AGENT_LOOP_SKILLS_ENABLED` | `true` | Progressive skill loading (`load_skill`) |
| `HARNESS_HOOKS_ENABLED` | `false` | Hook system |
| `TOOL_REGISTRY_EXTENSIONS_ENABLED` | `false` | Declarative tool registry extensions |
| `GOAL_JUDGE_ENABLED` | `false` | Independent goal judge |
| `SUBAGENT_DELEGATION_ENABLED` | `false` | Sub-agent delegation |
| `ACCEPTANCE_GATE_ENABLED` | configurable | Acceptance gate |
| `ACCEPTANCE_GATE_REFLECTION_LINK` | `false` | Gate ↔ reflection link |
| `ACCEPTANCE_GATE_BLOCK_ENABLED` | `false` | Upgrade gate to BLOCK |
| `ACCEPTANCE_GATE_STRICT_VALUE_GROUNDED` | `false` | Strict value grounding |
| `VISION_ROUTING_ENABLED` | `false` | Route image input to a vision tier |
| `DIFFICULTY_ROUTING_ENABLED` | `false` | Route by task complexity |
| `NATIVE_TOOL_CALLING_ENABLED` | `false` | Protocol-native tool calling |
| `PITFALL_MEMORY_ENABLED` | `false` | Pitfall memory |
| `BLIND_REVIEW_ENABLED` | `false` | Blind review |
| `CONTEXT_ACTIVE_COMPRESSION_ENABLED` | `false` | LLM-driven context compression |
| `AUTO_REPORT_CHARTS_ENABLED` | `true` | Auto-attach charts to reports |
| `DATAPREP_ENABLED` | `false` | DeepAnalyze data preparation |
| `PARSESTRUCT_ENABLED` | `false` | DeepAnalyze semi-structured parsing |
| `PDF_EXPORT_ENABLED` | `false` | PDF export |

## ✅ Tests & Evaluation

### Backend (offline)

```bash
.venv\Scripts\python.exe -m pytest tests/ -q -k "not test_agent_real"
```

### Agent loop (focused)

```bash
.venv\Scripts\python.exe -m pytest tests/test_agent_loop.py tests/test_agent_loop_mock.py -q
```

### Frontend

```bash
cd web
npm run test
npm run build
```

### Real LLM evaluation

```bash
.venv\Scripts\python.exe -m app.eval.runner --mode real --out docs/progress/eval-real.md --strict
```

## 📁 Repository Layout

```text
app/
├── main.py                         # FastAPI entry
├── config.py                       # configuration flags
├── api/
│   ├── middleware.py               # auth middleware
│   └── routes/                     # health / chat / export / harness / ...
├── core/
│   ├── agents/data_analyst/
│   │   ├── agent_loop.py           # model-driven agent loop
│   │   ├── graph.py                # compatibility assembly layer
│   │   ├── nodes.py                # fixed-pipeline compat nodes
│   │   ├── goal_judge.py           # independent stop judge
│   │   ├── subagent.py             # sub-agent delegation
│   │   ├── acceptance_gate.py      # acceptance gate
│   │   ├── caliber.py              # caliber registry
│   │   └── report_viz.py           # structured visualization reports
│   ├── harness/
│   │   ├── tool_registry.py        # declarative tool registry
│   │   ├── hooks.py                # hook system
│   │   └── loop_runtime.py         # loop prompt / compaction / todos / skills / delegation
│   ├── grounding.py                # numeric grounding
│   ├── tools/                      # SQL / Python / viz / data_prep / parse
│   ├── security/                   # permissions / DLP / audit / HITL
│   ├── integrations/mcp_client/    # MCP client
│   └── skills/store.py             # skills
│   ├── context_engineering.py      # 上下文工程：必选内容保护、压缩回读归档、KV/前缀缓存复用 (Phase 3)
│   ├── memory/
│   │   └── dual_time_memory.py     # 跨会话记忆：双时间维度、四类记忆、提取确认、撤回标记 (Phase 4)
│   ├── multiagent/
│   │   └── collaboration.py        # 委派式协作、Handoff 状态机、依赖图调度、检查修订循环 (Phase 5)
│   ├── self_evolving/
│   │   └── evolution.py            # Reflexion 反思循环、ACE 经验增量、SkillOpt、Meta-Harness (Phase 6)
│   └── infra/
│       └── sandbox.py              # 沙盒生命周期、三态恢复、持久化预算、Fencing Token、可观测性 (Phase 7)
├── eval/                           # evaluation runner / golden / judge
├── infrastructure/                 # LLM / vectorstore / cache / db / observability
└── models/                         # API contracts

web/                                # React 19 + TypeScript + Vite
├── src/
│   ├── components/                 # Chat / Report / Files / Skills / MCP / Settings
│   ├── lib/api.ts                  # API types and wrappers
│   └── test/                       # Vitest
└── package.json

docs/
├── progress/                       # evaluations and progress
├── specs/                          # implementation specs
└── diagrams/                       # architecture diagrams

tests/                              # offline pytest suites
scripts/                            # sample generators
data/                               # runtime data
```

## 🎈 Develop Your Own Analyst Agent

### 1. Point at Your Own Data Source

Configure the DSN in `.env` (SQLite, PostgreSQL, MySQL — any SQLAlchemy dialect). Table/column/row-level permissions apply automatically.

### 2. Add a Tool (One Line)

```python
# app/core/tools/my_tool.py
from app.core.harness.tool_registry import register

@register(name="my_tool", schema={...}, permission="read")
def my_tool(args, ctx):
    ...
```

The agent loop, `complete_with_tools`, and `/api/v1/harness/tools` pick it up automatically.

### 3. Add a Hook

```python
from app.core.harness.hooks import register_hook

register_hook("post_tool", my_audit_hook)
```

Audit, DLP, and output trimming all ride on these hook points — no node edits needed.

### 4. Evaluate

The `app/eval/` runner supports frozen snapshots, adversarial suites, and switch-matrix comparisons — so every flag change can be measured against a baseline before rollout.

## 👏 Contribution

We welcome all forms of contributions:

- New tools, hooks, skills, and MCP integrations
- Adversarial evaluation cases and golden scenarios
- UI/UX improvements to DA Console

Ground rules:

- One capability per flag, off by default, gradual rollout
- Pin the contract with tests before changing the implementation
- Domain guardrails are the core value — never removed for the sake of looking generic
- The generic harness is the foundation; guardrails hang on it

## 🤝 Acknowledgement

- **Harness design inspiration:** [learn-claude-code](https://github.com/shareAI-lab/learn-claude-code) — tool registry, hooks, goal loop, sub-agent patterns
- **Autonomous data science:** [DeepAnalyze](https://github.com/ruc-datalab/DeepAnalyze) — data preparation and semi-structured parsing pipeline ideas
- **Agent quality patterns:** Anthropic's multi-agent research and context-engineering guidance

This project borrows architecture ideas openly and credits the sources; it does not copy any closed-source code.

## 🗺 Roadmap

### Shipped

- [x] Model-driven agent loop
- [x] Declarative tool registry
- [x] Hook system
- [x] Goal judge
- [x] Sub-agent delegation
- [x] Structured visualization reports + auto charts
- [x] Numeric grounding repair
- [x] DA Console frontend
- [x] File library, skills, MCP, knowledge base
- [x] Async long tasks with progress observability
- [x] Cost ledger and budget alerts
- [x] Scheduled inspection / report cron
- [x] Extended PII redaction policies
- [x] Vision routing fallback
- [x] LLM-driven context compression
- [x] DeepAnalyze-inspired tools (data_prep / parse_semi_structured / PDF export)
- [x] Alma-inspired collaboration & governance (analysis board, Lead, Reviewer, Rearview, Swarm, Plugins, Team workspace)
- [x] Alma governance & optimization (Support Bot, semantic governance, quality loop, insights, data quality, perf baseline, report delivery, SSE, lazy views)
- [x] Alma P0/P1/P2 completion (SQLite stores, RBAC/tenant/audit, DuckDB/Excel/ClickHouse adapters, insight scheduler & notifications, eval regression, semantic versioning, plugin sandbox, report versions/HTML/CSV/multi-slide PPTX, OTel, team collaboration SSE)

### In Progress

- [x] False-positive calibration for the acceptance gate (FP/FN zeroed on the calibration matrix)
- [x] Quarantine marks for flaky tests (CI distinguishes known noise from new regressions)
- [x] Adversarial cases in the eval matrix (gate benefits are measurable)
- [ ] Switch-matrix real-LLM eval (needs a live endpoint, run per combination)
- [ ] Full real-LLM scenario convergence (smoke first, then full sweep)

## ⚠ Known Boundaries

- Real LLM output still needs continuous evaluation; the strict gate upgrades from disclose to BLOCK based on the measured false-positive rate
- Milvus / Redis / PostgreSQL are optional; the system degrades gracefully when unconfigured
- The Python sandbox is an analysis boundary, not a replacement for business-level permission checks
- Image analysis depends on a separately configured vision model
- Multi-replica capacity and long-horizon stability still need production validation

## Misc

If this project helps you, give it a GitHub Star ⭐

[![Star History Chart](https://api.star-history.com/svg?repos=kedamano/Enterprise-Data-Analyst-Agent&type=Date&legend=top-left)](https://star-history.com/#kedamano/Enterprise-Data-Analyst-Agent&type=date&legend=top-left)

---

<p align="center">
<strong>Data has boundaries, so conclusions have boundaries. Every step leaves a checkable trail.</strong>
</p>
