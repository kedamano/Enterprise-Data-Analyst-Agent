<p align="center" width="100%">
  <img src="web/public/logo.svg" alt="Enterprise Data Analyst Agent" style="width: 38%; min-width: 260px; display: block; margin: auto;">
</p>

<h1 align="center">企业级数据分析智能体</h1>
<p align="center"><strong>Enterprise Data Analyst Agent · 让每一个结论都有证据链</strong></p>

<p align="center">
  <a href="https://github.com/kedamano/Enterprise-Data-Analyst-Agent"><img src="https://img.shields.io/github/stars/kedamano/Enterprise-Data-Analyst-Agent?style=social&label=Stars" alt="GitHub Stars"/></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+"/>
  <img src="https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=white" alt="React 19"/>
  <img src="https://img.shields.io/badge/TypeScript-6-3178C6?logo=typescript&logoColor=white" alt="TypeScript"/>
  <img src="https://img.shields.io/badge/Vite-8-646CFF?logo=vite&logoColor=white" alt="Vite"/>
  <img src="https://img.shields.io/badge/blocking_tests-2254_passed-brightgreen" alt="Blocking tests"/>
  <img src="https://img.shields.io/badge/frontend_tests-197_passed-brightgreen" alt="Frontend tests"/>
  <img src="https://img.shields.io/badge/MCP-14_tools-6f42c1" alt="MCP tools"/>
  <img src="https://img.shields.io/badge/Skills-13-2ea44f" alt="Skills"/>
</p>

<p align="center">
  把业务问题变成<strong>可追溯、可验证、可交付</strong>的分析结论。<br/>
  不是“会写 SQL 的聊天框”，而是带证据链、验收门禁、口径治理、权限审计与交付能力的<strong>企业级数据分析 Harness</strong>。
</p>

<p align="center">
  <a href="http://127.0.0.1:8000/ui"><img src="https://img.shields.io/badge/打开%20DA%20Console-087F8C?style=for-the-badge" alt="打开 DA Console" height="32"></a>
</p>

---

## 📖 目录

- [为什么是它](#-为什么是它)
- [界面预览](#-界面预览)
- [最新动态](#-最新动态)
- [核心能力](#-核心能力)
- [架构总览](#-架构总览)
- [快速开始](#-快速开始)
- [MCP 与 Skills 预置](#-mcp-与-skills-预置)
- [真实评测与测试基线](#-真实评测与测试基线)
- [API 概览](#-api-概览)
- [配置项](#-配置项)
- [仓库结构](#-仓库结构)
- [二次开发](#-二次开发)
- [部署与安全](#-部署与安全)
- [Roadmap](#-roadmap)
- [已知边界](#-已知边界)
- [贡献](#-贡献)
- [对标与致谢](#-对标与致谢)

---

## 🎯 为什么是它

通用 ChatBI 能“生成 SQL”，但企业真正需要的是：**数字有出处、口径可解释、结论可验收、操作可审计、报告可交付**。

| 维度 | 通用 ChatBI | 本项目 |
|---|---|---|
| 分析方式 | 固定问答 / 单轮生成 | 模型驱动 Agent Loop + 固定流水线兼容；工具、钩子、Goal Judge、子 Agent 可插拔 |
| 数字可信 | 报告写完即结束 | `claim → sql_id → SQL → 行样本` 三层溯源；无源大额数值直接拦截 |
| 口径治理 | 靠提示词约定 | 口径注册表 + 语义治理 + 版本/回滚/影响面 + 验收门禁 |
| 安全边界 | 只读提示词 | 只读 SQL + AST 守卫 + RLS 视图 + Python/插件沙箱 + RBAC + DLP + HITL + 审计 |
| 交付形态 | Markdown 文本 | 结构化可视化报告 + 证据 ZIP + PDF + XLSX/CSV/HTML/PPTX + 分享/批注/版本 |
| 扩展生态 | 自己写工具 | MCP 双向接入 + Skills 渐进式加载 + 预置 13 个技能 / 5 个 MCP server |
| 质量验证 | 手工试几个问题 | 冻结快照 + 对抗用例 + 真实 LLM 评测 + 阻塞测试门 + 生产预检 |

**一句话**：把“分析结论”当成需要**举证、复核、签发**的交付物，而不是一段自由文本。

---

## 🖥 界面预览

### DA Console 工作台

<p align="center">
  <img src="docs/assets/screenshots/01-welcome.png" alt="DA Console 工作台首页" width="100%" />
</p>

<p align="center"><sub><b>工作台首页</b> — 可折叠标签侧栏、能力卡、真实资产入口与示例问题；底部支持附件、技能注入与快捷键。</sub></p>

<table>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/02-analysis-report.png" alt="分析报告、口径与假设账本" />
      <br />
      <sub><b>口径与假设账本</b> — 命中指标、单位/粒度/期间、维护人与版本，可内联纠正口径。</sub>
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/03-plan-editor.png" alt="可编辑分析计划" />
      <br />
      <sub><b>可编辑分析计划</b> — 修改步骤目标/工具、增删步骤后按新计划重跑。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/04-datasources.png" alt="数据源管理" />
      <br />
      <sub><b>数据源</b> — 只读接入业务数据库，统一页头、卡片与空态。</sub>
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/05-knowledge.png" alt="知识库管理" />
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
      <sub><b>分析任务板</b> — 四列看板：待办 / 进行中 / 待验收 / 完成，支持自动排队与人工验收。</sub>
    </td>
  </tr>
</table>

> 截图来自本地 Mock 模型 + 示例 SQLite 数据源；接入真实模型与数据源后界面一致。

---

## 🔥 最新动态

- **[2026.12.27] MCP 与 Skills 预置** — 预置只读 DBHub SQLite、DuckDB、Excel MCP（14 个工具）与 Anthropic `xlsx/pdf/docx/pptx`、Travis 数据科学/数据库/统计技能（共 13 个 Skills）；修复 mcp 2.x 外部工具 `input_schema` 丢失问题。
- **[2026.12.26] 真实 LLM 评测与生产验证** — `q_region_top` 真实模型 FINISH / 总体 PASS；真实 MySQL 8.0.26 live 13 passed；生产预检 11 PASS / 6 WARN / 0 FAIL；插件沙箱边界 8 passed；阻塞测试门 2254 passed。
- **[2026.12] Alma P0/P1/P2 收口** — 本地状态统一迁 SQLite；全部 Alma API 接入 RBAC/租户隔离/审计；DuckDB / Excel / ClickHouse 真实执行适配器；主动洞察调度与通知；质量闭环接评测 Runner；语义治理版本/回滚/影响面；签名插件子进程沙箱；报告版本/diff/HTML/CSV/多页 PPTX；OTel；团队协作 SSE。
- **[2026.12] Alma 治理与优化** — Support Bot、治理中心（语义治理 / 质量闭环 / 主动洞察 / 数据质量 / 性能基线）、诊断与预测 Skills、报告分享/批注/XLSX/PPTX、Lead LLM 拆解与人工确认、Swarm↔Board/Lead 联动、插件签名与权限、Team RBAC/租户隔离、Rearview 保留策略。
- **[2026.12] Harness 2.0** — 模型驱动循环运行在完整分析方法论上：并行工具调用、上下文压缩与 `read_archive` 回读、`update_todo`、`load_skill` 渐进式技能、`delegate_task` 隔离子任务、独立 Goal Judge。
- **[2026.12] DA Console UI 重构** — 可折叠标签侧栏、统一页面壳、报告/计划/假设账本；语义口径可解释/可纠正；分析计划可编辑后 `plan_override` 重跑；Alma 式任务板、主管、审查官、运行足迹、协作板、插件系统与团队工作区。
- **[2026.12] how-agentic 能力层（Phases 1-7）** — 轨迹持久化、ToolRegistry/VersionedStore/RunTrajectory、上下文工程、双时间维度记忆、多智能体协作、自进化（Reflexion/ACE/SkillOpt/Meta-Harness）、Agent Infra 沙盒。

---

## 🧠 核心能力

### 1. 模型驱动 Agent Loop

主入口是 `app/core/agents/data_analyst/agent_loop.py`。模型在循环中自主决定下一步，而不是被硬编码流水线牵着走：

```text
while not finished:
    模型看到：system prompt + task context + 可用工具 + 中间结果
    模型输出：下一步动作（工具调用 / 分析 / 反思 / 交付）
    Harness：校验动作 → 执行工具 → 观察结果 → 更新上下文
    Harness：检查停止条件（Goal Judge / Reflection / 收敛尾段）
```

核心约束：

- **工具调用**：`complete_with_tools` + `TOOL_REGISTRY`
- **停止决策**：`goal_judge` / reflection / tail-convergence
- **失败恢复**：`best_effort_report`、重规划、上下文压缩
- **失控保护**：迭代上限、墙钟上限、重复调用守卫、空名工具调用熔断

> 兼容模式：`AGENT_LOOP_ENABLED=false` 时回退到固定六节点流水线，既有测试与部署可平滑迁移。

### 2. Harness 2.0

`app/core/harness/loop_runtime.py` 把循环从“薄工具分发器”升级为完整分析 Harness：

| 能力 | 说明 |
|---|---|
| **真实分析师提示词** | `system.md` + `loop.md` + 安全条款；紧凑上下文、选中技能、Todo、跨会话记忆 |
| **并行工具调用** | 同一轮返回的独立数据工具并发执行；编排/控制工具保持顺序，结果按模型顺序落盘 |
| **上下文压缩 + 归档** | 旧/大工具结果压缩为摘要；完整载荷按内容哈希归档，可用 `read_archive` 回读；压缩行为显式披露 |
| **Todo 追踪** | `update_todo` 维护可见清单；计划自动播种；控制台实时渲染 |
| **渐进式 Skills** | 系统提示只列技能摘要；`load_skill` 按需加载正文，避免全量目录撑爆上下文 |
| **隔离子任务** | `delegate_task` 暴露子 Agent 运行时，带聚焦 brief 与证据切片 |
| **Goal Judge 门禁** | 独立裁判在 `submit_report` 前检查目标覆盖；不满足时追加一轮有界取证 |
| **结构化交付** | `submit_report` 支持 `key_findings` / `limitations` / `confidence`，折入 `state.analysis` 供溯源与验收门禁使用 |

### 3. 证据溯源与验收门禁

这是本项目与通用 ChatBI 的核心分水岭：

| 机制 | 作用 |
|---|---|
| **三层 Grounding** | `app/core/grounding.py`：直接匹配、单位换算、同步骤派生；编造或跨步骤拼接的数值被拒绝 |
| **验收门禁** | `acceptance_gate.py` + reflection link；按校准后的假阳性率决定“披露”还是“BLOCK” |
| **口径注册表** | `caliber.py` / `caliber_registry.py` 统一业务指标，拦截口径不一致 |
| **正文数值溯源** | 报告正文的大额数字必须能在工具结果/证据中找到出处；支持万/亿/百分比换算与同列合计/差值 |
| **Reflection** | 独立质量门检查证据、口径、统计严谨性与结论完整性；不通过可触发 REPLAN |
| **LLM Judge** | 离线 rubric 评分与真实模型评测共用同一套用例/指标 |

### 4. 企业级治理与安全

| 防线 | 说明 |
|---|---|
| **只读 SQL** | `sql_tool.py` / `sql_precheck.py` / `sql_ast_guard.py`：只读、单语句、AST 守卫、方言预检 |
| **行级权限（RLS）** | SQLite / MySQL / PostgreSQL 视图级行过滤；MySQL 路径先建视图再改写，失败则 `rls=degraded` 且不改写 |
| **Python 沙箱** | AST 预扫描 + 子进程隔离 + 超时 |
| **插件沙箱** | `PLUGIN_SANDBOX_MODE=subprocess / docker / auto`；审计钩子拦截网络/子进程/越界写入；插件目录只读、工作目录可写 |
| **数据权限** | 用户、租户、表/列/行级权限、配额 |
| **DLP 与脱敏** | 敏感列不进入 LLM 上下文；交付物保留原始值并带水印 |
| **审计与 HITL** | 全链路审计；高危动作二次确认，fail-closed |
| **可观测性** | `/metrics`、trace、请求耗时、成本与 token 预算、OTel span |

### 5. 交付与可视化

- 报告不是纯 Markdown：图表由真实查询结果在报告定稿后生成
- `GET /api/v1/analyze/report/viz` 返回结构化可视化载荷
- 前端用 ECharts / Recharts 交互渲染
- 导出 ZIP：报告 + SQL + 数据 + 溯源 + manifest
- 导出 PDF：`format=pdf`，`weasyprint` / `xhtml2pdf` 双后端
- 报告版本历史 / diff / HTML / CSV / 多页 PPTX / 只读分享链接 / 批注

### 6. Alma 式协作与治理

参考 [yetone/alma](https://github.com/yetone/alma) 的多智能体协作与治理设计，落到数据分析场景：

| 能力 | 模块 | 说明 |
|---|---|---|
| **分析任务板** | `app/core/boards/analysis_board.py` | 四列看板（待办 / 进行中 / 待验收 / 完成），自动排队、并行数、人工验收、CLARIFY 待确认 |
| **分析主管 Lead** | `app/core/lead/lead_service.py` | 只拆目标、编排线程、汇总汇报，不直接查数；按 needs you / finished / running 生成 digest |
| **审查官 Reviewer** | `app/core/reviewer/reviewer.py` | 独立审查证据、溯源、结论与统计严谨性；不通过打回 doing 并附问题；支持 relay / pincer / race / cover 编队 |
| **运行足迹 Rearview** | `app/core/rearview/ledger.py` | 封闭词表 + 诚实回执 `✓ / ! / ?`；只存链与标记，不存提示词/结果；导出仅公开列 |
| **协作板 Swarm** | `app/core/swarm/swarm.py` | 共享帖子、`@成员` 唤醒、`#频道`、`[done]` 标记、停滞监控 |
| **分析插件** | `app/core/plugins/plugin_system.py`、`sandbox.py` | manifest 注册、启停、权限白名单、HMAC 签名；签名插件在受限沙箱执行 |
| **团队工作区** | `app/core/team/workspace.py` | 成员角色（owner/editor/viewer）、租户隔离、提交协议、活动流、评论、负责人分配、在线心跳与 SSE |
| **支持助手** | `app/core/support/support_bot.py` | 空工具集、30 分钟内存会话、确定性入站/出站拦截、证据手动确认 |
| **治理中心** | `app/core/semantic_governance/`、`quality/`、`insights/`、`data_quality/`、`perf/` | 指标目录审批/血缘/冲突/版本/回滚/SQL 校验/影响面、反馈→评测集→回归门禁、告警规则/调度/通知/周报、数据画像/schema drift、性能基线与 OTel |
| **诊断/预测 Skills** | `app/core/skills/analytics_skills.py` | 异常检测（z-score/IQR）、贡献度拆解、cohort 留存、趋势预测与置信区间、DiD、PSM |
| **报告交付** | `app/core/reports/delivery.py` | 只读分享链接、批注、报告模板、版本历史/diff、XLSX/CSV/HTML/多页 PPTX 导出 |

前端侧栏入口：`#view=leads` / `#view=governance` / `#view=swarms` / `#view=team` / `#view=plugins` / `#view=rearview` / `#view=support`。

### 7. how-agentic 能力层（Phases 1-7）

叠加 [how-agentic](https://github.com/kedamano/how-agentic) 9 张能力文件的完整能力层，全部以 fail-open 增量方式加载，不改现有核心逻辑：

| 阶段 | 模块 | 核心能力 |
|---|---|---|
| 1 | Agent Loop | 运行轨迹持久化、`finish_reason` 校验、所有返回路径 best-effort 交付 |
| 2 | 工具接入与 Harness | `ToolRegistry` 统一执行流水线、MCP 双阶段接入、`VersionedStore` TOCTOU 安全原子替换、`RunTrajectory` |
| 3 | 上下文工程 | 必选内容保护（超预算抛 `InputTooLong`）、压缩回读归档（内容哈希 key）、KV/前缀缓存复用 |
| 4 | 跨会话记忆 | 双时间维度 `valid_from`/`received_on`、`current`/`latest_revision` 分离、四类记忆、提取确认、撤回标记非物理删除 |
| 5 | 多智能体协作 | 委派式三层、`HandoffMachine` 原子路由、`DependencyGraphScheduler` 原子领取、`RevisionLoop` 硬上限+达标退出 |
| 6 | 自进化智能体 | `ReflexionLoop`、`ACEExperienceStore`、`SkillOpt` 有界编辑+双集验证、`MetaHarness` 独立验收器 |
| 7 | Agent Infra 沙盒 | 沙盒生命周期（容器+工作卷）、三态中断恢复、持久化预算、`FencingToken`、`SpanTrace` |

> 不适用能力：`embodied-vla-agent`（需物理形态/GPU/SAPIEN）、`agentic-rl-training`（需 GPU+verl）。

---

## 🏗 架构总览

```mermaid
flowchart TB
    UI["DA Console<br/>React 19 + TypeScript + Vite"] --> API["FastAPI<br/>app/api/routes"]
    API --> LOOP["Agent Loop<br/>agent_loop.py"]
    API --> HARNESS["Harness<br/>tool_registry / hooks / loop_runtime"]
    LOOP --> HARNESS
    HARNESS --> TOOLS["工具层<br/>SQL / Python / Viz / DataPrep / Parse"]
    HARNESS --> MCP["MCP 客户端<br/>DBHub / DuckDB / Excel / ..."]
    HARNESS --> SKILLS["Skills<br/>SKILL.md 渐进式加载"]
    TOOLS --> GROUND["Grounding / 验收门禁 / 口径注册表"]
    TOOLS --> SEC["安全层<br/>RBAC / RLS / DLP / 审计 / HITL"]
    GROUND --> REPORT["报告与交付<br/>Viz / ZIP / PDF / XLSX / PPTX"]
    SEC --> REPORT
    REPORT --> UI
    API --> GOV["Alma 治理与协作<br/>Board / Lead / Reviewer / Swarm / Team / Governance"]
    GOV --> UI
    API --> INFRA["基础设施<br/>LLM Router / VectorStore / Cache / DB / OTel"]
    LOOP --> INFRA
    TOOLS --> INFRA
```

### 关键目录

```text
app/
├── main.py                         # FastAPI 入口
├── config.py                       # 配置开关
├── api/routes/                     # health / chat / export / harness / mcp / skills / ...
├── core/
│   ├── agents/data_analyst/        # agent_loop / graph / nodes / goal_judge / subagent / acceptance_gate / ...
│   ├── harness/                    # tool_registry / hooks / loop_runtime / capability
│   ├── tools/                      # sql_tool / python_tool / viz_tool / data_prep_tool / parse_structured_tool
│   ├── grounding.py                # 三层数值溯源
│   ├── security/                   # 权限 / DLP / 审计 / HITL
│   ├── integrations/mcp_client/    # MCP 客户端（入）
│   ├── integrations/mcp_server.py  # MCP 服务端（出，只读工具）
│   ├── skills/                     # SkillStore / analytics_skills
│   ├── boards/ lead/ reviewer/     # Alma 协作
│   ├── rearview/ swarm/ plugins/   # 运行足迹 / 协作板 / 插件
│   ├── team/ support/ governance/  # 团队 / 支持助手 / 治理
│   ├── context_engineering.py      # 上下文工程
│   ├── memory/dual_time_memory.py  # 双时间维度记忆
│   ├── multiagent/collaboration.py # 多智能体协作
│   ├── self_evolving/evolution.py  # 自进化
│   └── infra/sandbox.py            # Agent Infra 沙盒
├── eval/                           # 评测 runner / golden / judge
├── infrastructure/                 # LLM / vectorstore / cache / db / observability
└── models/                         # API 契约

web/                                # React 19 + TypeScript + Vite
├── src/components/                 # Chat / Report / Files / Skills / MCP / Settings / ...
├── src/lib/api.ts                  # API 类型与封装
└── src/test/                       # Vitest

data/
├── mcp_servers.json                # MCP 预置
├── skills/                         # Skills 预置（含 ATTRIBUTION.md）
├── sample_analytics.duckdb         # DuckDB 样例库
└── sample_sales.xlsx               # Excel 样例

docs/
├── progress/                       # 评测、live 验证、预检、MCP/Skills 预置记录
├── specs/                          # 实现规格
└── 部署上线.md                     # 部署与上线清单

tests/                              # 离线 pytest 套件
scripts/                            # 样例生成 / 预置 / 预检 / live 探针
```

---

## 🚀 快速开始

### 1. 环境准备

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

> `seed_mcp_and_skills.py` 幂等：预置 MCP server、导入 Skills、生成 DuckDB/Excel 样例文件；已存在则跳过。

### 2. 配置模型

```bash
cp .env.example .env
```

```dotenv
LLM_API_KEY=your-key
LLM_BASE_URL=https://your-openai-compatible-endpoint/v1
LLM_MODEL=your-model
```

任何 OpenAI 兼容端点均可（vLLM、OpenRouter、本地推理网关等）。

### 3. 启动

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/ui>。

### 4. 前端开发

```bash
cd web
npm install
npm run dev
npm run build
npm run test
```

### 5. 离线演示（无需 API Key）

```bash
python tests/run_demo.py
```

### 6. 可选中间件

```bash
docker compose up -d redis postgres milvus
```

不配置 Redis / PostgreSQL / Milvus 时，系统自动使用进程内/SQLite 回退；配置了但连不上会显式留痕，不静默降级。

---

## 🔌 MCP 与 Skills 预置

### MCP 预置（`data/mcp_servers.json`）

| id | 上游 | 版本 | 工具数 | 默认 | 说明 |
|---|---|---|---:|---|---|
| `dbhub-sqlite` | [bytebase/dbhub](https://github.com/bytebase/dbhub) | `2.7.2` | 2 | 启用·只读 | `execute_sql` / `search_objects`；`config/mcp/dbhub.toml` 强制 `readonly = true`，默认指向 `data/sample_enterprise.db` |
| `duckdb-motherduck` | [motherduckdb/mcp-server-motherduck](https://github.com/motherduckdb/mcp-server-motherduck) | `1.1.1` | 4 | 启用·只读 | `execute_query` / `list_databases` / `list_tables` / `list_columns`；默认指向 `data/sample_analytics.duckdb` |
| `excel-mcp-readonly` | [haris-musa/excel-mcp-server](https://github.com/haris-musa/excel-mcp-server) | `2.6.1` | 8 | 启用·只读 | `describe_workbook` / `read_range` / `find_cells` 等；`--read-only --allow-dir data` |
| `fetch` | [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) | `2026.12.25` | 1 | 停用 | 官方只读网页抓取；会访问外网/内网 URL，确认网络边界后启用 |
| `chart-antv` | [antvis/mcp-server-chart](https://github.com/antvis/mcp-server-chart) | `0.9.10` | 27 | 停用 | 默认调用 AntV 公网渲染服务，有数据出境风险；自建 `VIS_REQUEST_SERVER` 后再启用 |

- 预置 server 全部 `read_only: true`；DBHub 由 TOML 强制只读，DuckDB 由 server 只读模式强制，Excel 由 `--read-only` 强制。
- 真实握手：`build_mcp_tools_report()` 返回 **14 个命名空间工具、skipped=[]**。
- 真实调用：DBHub 查 `fact_sales` 返回 `3120`；DuckDB 返回 3 行；Excel 读取 `sample_sales.xlsx` 成功；写操作均被拒绝。
- 详细记录：[docs/progress/mcp-skills-presets.md](docs/progress/mcp-skills-presets.md)。

### Skills 预置（`data/skills/`）

| 本地 id | 上游 | 许可 |
|---|---|---|
| `xlsx` / `pdf` / `docx` / `pptx` | [anthropics/skills](https://github.com/anthropics/skills) | Apache-2.0 |
| `data-science` / `database-expert` / `data-engineering` / `statistics-verifier` | [travisjneuman/.claude](https://github.com/travisjneuman/.claude) | MIT |

加上项目自建 5 个技能，`SkillStore` / `catalog` 共 **13 个技能**；来源与许可见 [data/skills/ATTRIBUTION.md](data/skills/ATTRIBUTION.md)。

---

## 📊 真实评测与测试基线

### 26 场景真实 LLM 评测（`qoder/auto`）

| 指标 | 结果 |
|---|---:|
| FINISH 率 | 0.923 |
| 断言通过率 | 0.808 |
| 工具成功率 | 0.963 |
| 溯源覆盖率 | 0.959 |
| 溯源 claims | 932 / 972 |
| 疑似幻觉率 | 0.0412 |
| 平均耗时 | 68.128s |

### 最新单用例真实评测（`q_region_top`）

| 模型 / 预算 | 状态 | findings | 溯源 | 幻觉率 | 总体 | 主要缺口 | 耗时 |
|---|---|---:|---|---:|---|---|---:|
| `trae/DeepSeek-V4-Flash` / 1024 | FINISH | 0 | 0/0 | None | **PASS** | 断言 `min_findings=1` 未过 | 208.4s |
| `trae/deepseek-v4.1-flash` / 4096 | FINISH | 7 | 40/40 | 0.0 | FAIL | 正文 2 个大额数值无出处 | 203.9s |
| `trae/DeepSeek-V4-Flash` / 4096 | FINISH | 3 | 19/19 | 0.0 | FAIL | 正文 1 个大额数值无出处；未调用 `schema_search` | 265.5s |

> 真实 LLM 路径已能稳定收敛到 FINISH；全门禁 PASS 仍受模型输出质量（结构化 findings / 正文数值溯源 / 工具选择）限制，未放宽断言。详见 [docs/progress/eval-real-state.md](docs/progress/eval-real-state.md)。

### 测试与 live 验证基线

| 验证项 | 结果 |
|---|---|
| 后端阻塞门（`-m "not quarantine"`） | **2254 passed, 26 skipped, 289 deselected, 0 failed, 0 errors**（559.43s） |
| 前端 Vitest | **33 files / 197 tests passed** |
| 前端构建 | `npm run build` 通过 |
| 真实 MySQL 8.0.26 live | **13 passed** |
| Live 数据源探针 | **3 PASS / 0 SKIP / 0 FAIL**（MySQL / DuckDB / Excel） |
| 生产预检（真实 LLM 后端） | **11 PASS / 6 WARN / 0 FAIL**（`llm_mode=real`、`llm_probe` 可达） |
| 插件沙箱边界 | **8 passed** |
| MCP / Skills 相关回归 | **125 passed**（非 quarantine） |
| Quarantine job | 282 passed, 6 failed, 1 skipped（已知隔离区失败，不阻塞主门） |

### 复跑命令

```bash
# 后端阻塞门
MOCK_LLM=true AUTH_ENABLED=false AGENT_LOOP_ENABLED=false \
  pytest tests -q -m "not quarantine" --ignore=tests/test_agent_real.py \
  --ignore=tests/test_pg_live.py --ignore=tests/test_redis_live.py \
  --ignore=tests/test_milvus_live.py --ignore=tests/test_export.py

# 前端
cd web && npm run test && npm run build

# 真实 LLM 评测
python -m app.eval.runner --mode real --ids q_region_top --out docs/progress/eval-real.md

# 生产预检
python scripts/prod_preflight.py --base-url http://127.0.0.1:8000 --skip-analyze

# Live 数据源探针
python scripts/live_datasource_check.py
```

---

## 🔌 API 概览

| Method | Path | 说明 |
|---|---|---|
| `GET` | `/api/v1/health` | 健康状态、LLM 降级、数据源、知识库/预算后端 |
| `POST` | `/api/v1/chat/analyze/stream` | SSE 流式分析 |
| `GET` | `/api/v1/analyze/report/viz` | 结构化可视化报告 |
| `GET` | `/api/v1/harness/tools` | 工具注册表 |
| `GET` | `/api/v1/harness/hooks` | 钩子系统 |
| `POST` | `/api/v1/harness/goal-judge` | 独立 Goal Judge |
| `POST` | `/api/v1/harness/subagents/run` | 运行子 Agent |
| `POST` | `/api/v1/harness/subagents/delegate` | 委派子 Agent |
| `GET` | `/api/v1/mcp/servers` | 外部 MCP server 清单 |
| `GET` | `/api/v1/mcp/servers/agent/tools` | Agent 可用的外部只读工具（带 schema） |
| `GET` | `/api/v1/mcp/tools` | 本服务对外暴露的只读 MCP 工具 |
| `GET` | `/api/v1/skills` | Skills 清单 |

完整路由见 `app/api/routes/`。

---

## ⚙ 配置项

以下为 `app/config.py` 中常用开关（默认值以代码为准）：

| 开关 | 默认 | 说明 |
|---|---|---|
| `AGENT_LOOP_ENABLED` | `true` | 模型驱动 Agent Loop |
| `AGENT_LOOP_PARALLEL_TOOLS_ENABLED` | `true` | 同一轮独立工具并发执行 |
| `AGENT_LOOP_CONTEXT_COMPACT_ENABLED` | `true` | 长工具历史压缩/归档 + `read_archive` |
| `AGENT_LOOP_TODO_ENABLED` | `true` | Todo 清单（`update_todo`） |
| `AGENT_LOOP_SKILLS_ENABLED` | `true` | 渐进式技能加载（`load_skill`） |
| `HARNESS_HOOKS_ENABLED` | `false` | 钩子系统 |
| `TOOL_REGISTRY_EXTENSIONS_ENABLED` | `false` | 声明式工具注册扩展 |
| `GOAL_JUDGE_ENABLED` | `false` | 独立 Goal Judge |
| `SUBAGENT_DELEGATION_ENABLED` | `false` | 子 Agent 委派 |
| `ACCEPTANCE_GATE_ENABLED` | `false` | 验收门禁 |
| `ACCEPTANCE_GATE_REFLECTION_LINK` | `false` | 门禁 ↔ Reflection 联动 |
| `ACCEPTANCE_GATE_BLOCK_ENABLED` | `false` | 门禁升级为 BLOCK |
| `ACCEPTANCE_GATE_STRICT_VALUE_GROUNDED` | `false` | 严格数值溯源 |
| `VISION_ROUTING_ENABLED` | `false` | 图片输入路由到视觉模型 |
| `DIFFICULTY_ROUTING_ENABLED` | `false` | 按任务复杂度路由 |
| `NATIVE_TOOL_CALLING_ENABLED` | `false` | 协议原生工具调用 |
| `PITFALL_MEMORY_ENABLED` | `false` | 踩坑记忆 |
| `BLIND_REVIEW_ENABLED` | `false` | 盲审 |
| `CONTEXT_ACTIVE_COMPRESSION_ENABLED` | `false` | LLM 主动上下文压缩 |
| `AUTO_REPORT_CHARTS_ENABLED` | `true` | 报告自动附图 |
| `PDF_EXPORT_ENABLED` | `false` | PDF 导出（需可选依赖） |
| `PLUGIN_SANDBOX_MODE` | `subprocess` | 插件沙箱：`subprocess / docker / auto` |
| `MCP_SERVERS_PATH` | `data/mcp_servers.json` | 外部 MCP server 配置 |
| `SKILLS_DIR` | `data/skills` | Skills 目录 |

---

## 🧩 二次开发

### 1. 接入自己的数据源

在 `.env` 配置 DSN（SQLite / PostgreSQL / MySQL / DuckDB / Excel / ClickHouse 等），表/列/行级权限自动生效。

### 2. 加一个工具（一行注册）

```python
# app/core/tools/my_tool.py
from app.core.harness.tool_registry import register

@register(name="my_tool", schema={...}, permission="read")
def my_tool(args, ctx):
    ...
```

Agent Loop、`complete_with_tools`、`/api/v1/harness/tools` 会自动发现。

### 3. 加一个 Hook

```python
from app.core.harness.hooks import register_hook

register_hook("post_tool", my_audit_hook)
```

审计、DLP、大输出裁剪都挂在这些 hook 点上，不需要改节点。

### 4. 加一个 Skill

在 `data/skills/<id>/SKILL.md` 写 YAML frontmatter + Markdown 正文，或在 Skills 页面导入 zip；`load_skill` 会按需加载。

### 5. 加一个 MCP server

在 MCP 页面新增，或编辑 `data/mcp_servers.json`；只有显式 `read_only: true` 的 server 才会进入 Agent 工具表。

### 6. 评测驱动迭代

`app/eval/` 支持冻结快照、对抗用例、开关矩阵对比；每个 flag 变更都可以先对基线跑分再上线。

---

## 🚢 部署与安全

- **上线前预检**：`python scripts/prod_preflight.py --base-url http://127.0.0.1:8000 --env-file .env --out docs/progress/prod-preflight.md`
  - 覆盖真实 LLM 配置、`LLM_NO_FALLBACK`、鉴权、中间件、`/health`、`/health/llm` 主动探测、数据源 DSN 脱敏、`/metrics`、鉴权拦截、端到端 analyze、多副本健康。
- **鉴权**：默认 `AUTH_ENABLED=false`；生产必须置于反向代理/网关之后，并启用 `AUTH_ENABLED=true` + `AUTH_KEYS` / `USER_AUTH_ENABLED`。
- **HTTPS**：建议在网关终止 TLS；SSE 端点关闭代理缓冲。
- **多租户**：`DEFAULT_TENANT` 非空时记忆与知识按租户隔离；数据源隔离由 DSN 决定。
- **插件沙箱**：默认 `subprocess`（`python -I` + 审计钩子）；可选 `docker`（`--network none --read-only --cap-drop ALL --user 65534:65534`），Docker 不可用时响亮失败。
- **MCP 安全**：只读 server 才进入 Agent；`fetch` / `chart-antv` 默认停用；DBHub 只读 TOML、Excel `--allow-dir data`。
- **数据出口**：进 LLM 上下文的样本默认脱敏；导出 CSV/SQL 保留原始值，对外分享前需确认。
- 详细部署清单见 [docs/部署上线.md](docs/部署上线.md)。

---

## 🗺 Roadmap

### 已交付

- [x] 模型驱动 Agent Loop
- [x] 声明式 Tool Registry
- [x] Hook 系统
- [x] Goal Judge
- [x] 子 Agent 委派
- [x] 结构化可视化报告 + 自动图表
- [x] 数值溯源修复
- [x] DA Console 前端
- [x] 文件库、Skills、MCP、知识库
- [x] 异步长任务与进度可观测
- [x] 成本账本与预算告警
- [x] 定时巡检 / 报告 cron
- [x] 扩展 PII 脱敏策略
- [x] 视觉路由回退
- [x] LLM 主动上下文压缩
- [x] DeepAnalyze 风格工具（`data_prep` / `parse_semi_structured` / PDF 导出）
- [x] Alma 式协作与治理（任务板 / Lead / Reviewer / Rearview / Swarm / Plugins / Team）
- [x] Alma 治理与优化（Support Bot / 语义治理 / 质量闭环 / 洞察 / 数据质量 / 性能基线 / 报告交付 / SSE / 懒加载）
- [x] Alma P0/P1/P2 收口（SQLite / RBAC / 适配器 / 调度 / 沙箱 / 报告 / OTel / 协作）
- [x] 真实 MySQL 8.0.26 live、生产预检、插件沙箱边界、真实 LLM 评测收敛
- [x] MCP / Skills 预置（DBHub / DuckDB / Excel / Anthropic / Travis）

### 进行中

- [ ] 真实 LLM 全场景全断言收敛（当前 `q_region_top` 已 FINISH/PASS，但 `min_findings` / 正文溯源仍有缺口）
- [ ] PostgreSQL / Redis / Milvus 服务端 live 验证
- [ ] Docker 插件沙箱真实容器实跑
- [ ] 开关矩阵真实 LLM 评测（按组合跑）
- [ ] 多副本容量与长时稳定性生产验证

---

## ⚠ 已知边界

- 真实 LLM 输出仍需持续评测；严格门禁会根据校准后的假阳性率从“披露”升级为“BLOCK”。
- Milvus / Redis / PostgreSQL 为可选中间件；未配置时自动回退，配置了但不可达会显式留痕。
- Python 沙箱是分析边界，不替代业务级权限校验。
- 图片分析依赖单独配置的视觉模型。
- 真实 LLM 评测中，模型仍可能出现结构化 findings 缺失、正文数值无出处或工具选择偏差；这些是当前重点打磨项。
- 多副本容量与长时稳定性仍需生产验证。

---

## 🤝 贡献

欢迎任何形式的贡献：

- 新工具、Hook、Skill、MCP 集成
- 对抗评测用例与 golden 场景
- DA Console 的 UI/UX 改进
- 文档、部署脚本与生产验证

基本约定：

- 一个能力一个 flag，默认关闭，逐步放量
- 先写测试钉住契约，再改实现
- 领域护栏是核心价值，不为了“看起来通用”而删除
- 通用 Harness 是底座，护栏挂在底座上

---

## 🙏 对标与致谢

本项目在设计上对标并借鉴了以下高星/高质量开源项目，特此致谢：

| 项目 | 借鉴点 | 本项目的落地 |
|---|---|---|
| [yetone/alma](https://github.com/yetone/alma) | 多智能体协作、任务板、审查官、运行足迹、治理中心 | 分析任务板、Lead、Reviewer、Rearview、Swarm、Team、Plugin、Governance |
| [ruc-datalab/DeepAnalyze](https://github.com/ruc-datalab/DeepAnalyze) | 自主数据科学、数据准备、半结构化解析 | `data_prep`、`parse_semi_structured`、报告交付 |
| [shareAI-lab/learn-claude-code](https://github.com/shareAI-lab/learn-claude-code) | Harness、工具注册表、Hooks、Goal Loop、子 Agent | `agent_loop.py`、`tool_registry.py`、`hooks.py`、`goal_judge.py`、`subagent.py` |
| [kedamano/how-agentic](https://github.com/kedamano/how-agentic) | 7 阶段 Agent 能力层 | 轨迹、上下文工程、双时间记忆、多智能体、自进化、沙盒 |
| [anthropics/skills](https://github.com/anthropics/skills) | 官方 Skills 规范与文档技能 | 预置 `xlsx/pdf/docx/pptx` |
| [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) | MCP 协议与参考实现 | MCP 双向接入与只读工具暴露 |

> 本项目公开借鉴架构与接口设计，不复制任何闭源代码；预置 Skills 保留上游 LICENSE 与来源说明。

---

## ⭐ Star History

如果这个项目对你有帮助，欢迎点一个 Star。

[![Star History Chart](https://api.star-history.com/svg?repos=kedamano/Enterprise-Data-Analyst-Agent&type=Date&legend=top-left)](https://star-history.com/#kedamano/Enterprise-Data-Analyst-Agent&type=date&legend=top-left)

---

<p align="center">
  <strong>数据有边界，结论才有边界。每一步都留下可检查的痕迹。</strong>
</p>
