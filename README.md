<p align="center">
  <img src="web/public/logo.png" alt="Enterprise Data Analyst Agent" width="220" />
</p>

<div align="center">

# Enterprise Data Analyst Agent

**DA Console · 企业数据分析智能体**

一个面向企业级数据分析场景的 Agent harness：把业务问题转换成**可追踪、可验证、可交付**的数据分析结果。

**模型驱动下一步 · 工具证据可溯源 · 口径校验 · 质量门禁 · 可视化交付**

[![Python](https://img.shields.io/badge/Python-3.13%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=white)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5%2B-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Vite](https://img.shields.io/badge/Vite-6%2B-646CFF?logo=vite&logoColor=white)](https://vite.dev/)
[![Tests](https://img.shields.io/badge/offline_tests-100%2B-green)](#测试与评测)
[![Eval](https://img.shields.io/badge/real_llm_eval-converged-brightgreen)](#真实-llm-评测)

</div>

> **一句话定位**：它不是一个"接个大模型让它写 SQL"的 demo。它的核心设计是：
> **模型决定下一步，但每一份结论都必须经过工具证据、数值溯源、口径校验、质量门禁和可交付报告。**

---

## 为什么值得看

传统企业数据分析工具通常把"取数""分析""出报告"拆成三个独立环节，结果经常是：

- SQL 写出来了，但没人知道数字从哪来；
- 报告很漂亮，但结论没有证据；
- 口径不统一，同一指标两个部门算出来不一样；
- 模型输出不可控，容易"看起来对，实际上编造"；
- 权限、审计、脱敏、成本、可观测性没有进入设计。

本项目把这些问题当成**第一类问题**处理。它不是简单的 Chat UI，而是一套面向数据分析师的 Agent harness：

```text
业务问题
  → 理解业务目标
  → 模型驱动单循环：模型自主选择下一步工具
  → 工具层：schema / profile / SQL / Python / 可视化 / MCP / Skills
  → 数值溯源与 grounding
  → 口径注册表与验收门禁
  → Reflection / Goal Judge / 子 Agent 复核
  → 结构化报告 + 可视化 + 证据导出
```

**五个设计目标：**

1. **让模型自主行动**：由模型决定下一步调用什么工具，而不是把流程写死。
2. **让每个结论可追踪**：所有数值沿 `claim -> sql_id -> SQL -> 行样本` 回查。
3. **让输出可交付**：报告、图表、SQL、数据、证据可以一起导出。
4. **让系统可治理**：权限、审计、脱敏、预算、降级、可观测性都在系统里。
5. **让能力可扩展**：工具注册表、Hook、MCP、Skills、子 Agent 都是扩展点。

---

## 界面预览

<p align="center">
  <img src="docs/images/ui-home.png" alt="DA Console 首页" width="860" />
</p>

<p align="center">
  <img src="docs/images/ui-report.png" alt="DA Console 报告与执行过程" width="860" />
</p>

<p align="center">
  <img src="docs/images/ui-run-timeline.png" alt="执行过程时间线" width="860" />
</p>

---

## 功能矩阵

| 能力 | 说明 | 状态 |
|---|---|---|
| 模型驱动单循环 | 模型自主选择下一步工具，非固定流水线 | ✅ 已落地 |
| 声明式工具注册表 | `TOOL_REGISTRY` 加工具只改一处 | ✅ 已落地 |
| Hook 系统 | 审计、脱敏、大输出裁剪等横切能力可插拔 | ✅ 已落地 |
| 独立 Goal Judge | 降低"证据不足却 PASS"的早停风险 | ✅ 已落地 |
| 子 Agent 委托 | 独立上下文、盲评、专家复核 | ✅ 已落地 |
| 数值溯源 | 直接匹配、单位换算、同步骤派生三层验证 | ✅ 已落地 |
| 验收门禁 | 披露 / BLOCK，按误报率校准 | ✅ 已落地 |
| 口径管理 | 统一业务口径，阻止口径错配 | ✅ 已落地 |
| SQL / Python 安全 | 只读、单语句、AST 防护、沙箱 | ✅ 已落地 |
| 权限 / 审计 / 脱敏 | 用户、租户、数据权限、HITL、DLP | ✅ 已落地 |
| MCP / Skills | 外部工具与能力包接入 | ✅ 已落地 |
| 知识库 / 文件库 | 混合检索、目录树、上传预览 | ✅ 已落地 |
| 可视化报告 | 结构化 `chart_spec` + ECharts / Recharts | ✅ 已落地 |
| DeepAnalyze 借鉴工具 | `data_prep` / `parse_semi_structured` / PDF 导出 | ✅ 已落地 |
| 真实 LLM 评测 | 场景矩阵、冻结快照、校准用例 | ✅ 进行中 |

---

## 核心能力

### 模型驱动单循环

主分析入口是 `app/core/agents/data_analyst/agent_loop.py`。它不是固定六节点流水线，而是模型在循环中自主选择下一步：

```text
while not finished:
    model 看到 系统提示 + 任务上下文 + 可用工具 + 中间结果
    model 输出下一步 action
    harness 校验 action，调用工具，观察结果
    harness 判断是否满足停止条件
```

核心约束：

- 工具调用：`complete_with_tools` / `TOOL_REGISTRY`
- 任务分解：模型可逐步生成计划并调用工具
- 停止判断：`goal_judge` / Reflection / 收敛尾部检查
- 失败恢复：`best_effort_report`、重规划、上下文压缩
- 防失控：iteration 上限、wall-clock 上限、repeat guard、unnamed call breaker

### 工具注册表与 Hook

工具和横切能力不再散落在多个文件里硬编码：

- `app/core/harness/tool_registry.py`：声明式工具注册表，加工具只改一处
- `app/core/harness/hooks.py`：Hook 事件系统，用于审计、脱敏、大输出裁剪等横切能力
- `app/core/agents/data_analyst/goal_judge.py`：独立目标判官，降低提前停止风险
- `app/core/agents/data_analyst/subagent.py`：子 Agent 委托机制

### 企业级护栏

这是本项目区别于通用 Chat Agent 的核心：

| 护栏 | 说明 |
|---|---|
| **数值溯源** | `app/core/grounding.py` 三层匹配：直接匹配、单位换算、同步骤派生。真编造和跨步骤拼凑仍判无出处 |
| **验收门禁** | `acceptance_gate.py` + Reflection 联动；按误报率决定披露还是 BLOCK |
| **口径管理** | `caliber.py` / `caliber_registry.py` 统一业务口径，阻止口径错配 |
| **SQL 安全** | `sql_tool.py`、`sql_precheck.py`、`sql_ast_guard.py`：只读、单语句、AST 防护、方言预检 |
| **Python 沙箱** | AST 预扫 + 子进程隔离 + 超时 |
| **数据权限** | 用户、租户、表/列/行级权限、配额 |
| **脱敏与 DLP** | 敏感列不进 LLM 上下文；交付物保留原值并有水印 |
| **审计与 HITL** | 全量审计；高危动作二次确认，fail-closed |
| **可观测性** | `/metrics`、trace、请求计时、成本与 token 预算 |

### 能力接入

- **MCP**：`app/core/integrations/mcp_client/` 管理外部 MCP server
- **Skills**：`app/core/skills/store.py` 支持 `SKILL.md` 目录形态和 zip 导入
- **知识库**：BM25 + 向量混合检索、可选重排、多跳拆分、query rewrite、低置信回退
- **文件库**：目录树、上传、预览、下载、搜索、路径逃逸拦截
- **附件解析**：CSV / Excel / 文本 / 图片进入上下文

### 可视化报告

报告不再是纯 Markdown：

- Reporter 定稿后基于真实查询结果自动生成图表
- `GET /api/v1/analyze/report/viz` 返回结构化可视化数据
- 前端支持 ECharts / Recharts 交互式渲染
- 支持导出 zip：报告 + SQL + 数据 + 溯源 + manifest
- 支持导出 PDF（`format=pdf`，weasyprint / xhtml2pdf 双后端）

---

## 架构

```text
web/ React 19 + TypeScript + Vite
        │
        ▼
app/api/routes/ FastAPI
        │
        ▼
app/core/agents/data_analyst/
  ├── agent_loop.py        模型驱动单循环
  ├── graph.py             兼容编排 / 装配层
  ├── nodes.py             固定流水线兼容节点
  ├── goal_judge.py        独立目标判官
  ├── subagent.py          子 Agent 委托
  ├── acceptance_gate.py   验收门禁
  ├── caliber.py           口径管理
  ├── report_viz.py        结构化可视化报告
  └── sources.py           数据源与证据
        │
        ▼
app/core/harness/
  ├── tool_registry.py     声明式工具注册表
  └── hooks.py             Hook 系统
        │
        ▼
app/core/tools/
  ├── sql_tool.py          只读 SQL
  ├── python_tool.py       Python 沙箱
  ├── viz_tool.py          可视化
  ├── data_prep_tool.py    数据预处理（DeepAnalyze 借鉴）
  └── parse_structured_tool.py  半结构化解析（DeepAnalyze 借鉴）
        │
        ▼
app/core/grounding.py      数值溯源
app/core/security/         权限 / 脱敏 / 审计 / HITL
app/core/integrations/     MCP
app/core/skills/           Skills
app/core/filestore.py      文件库
app/infrastructure/        LLM / vectorstore / cache / db / observability
```

### 模型驱动单循环与固定流水线的关系

- `AGENT_LOOP_ENABLED=true`：进入模型驱动单循环，由模型决定下一步工具
- `AGENT_LOOP_ENABLED=false`：回退到固定流水线，保持兼容
- 新能力默认关闭，灰度推进，不破坏既有离线行为

---

## 快速开始

### 1. 准备环境

```bash
python -m venv .venv

# Windows PowerShell
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
python scripts/generate_sample.py
python scripts/generate_analyst_sample.py
```

### 2. 配置 LLM

复制 `.env.example` 为 `.env`：

```bash
cp .env.example .env
```

配置 OpenAI 兼容端点：

```dotenv
LLM_API_KEY=your-key
LLM_BASE_URL=https://your-openai-compatible-endpoint/v1
LLM_MODEL=your-model
```

### 3. 启动后端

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

### 5. 离线 Demo

无需 API Key，可跑通端到端：

```bash
python tests/run_demo.py
```

---

## 真实 LLM 评测

最近一组完整真实 LLM 评测（`qoder/auto`，26 场景合并）：

| 指标 | 结果 |
|---|---:|
| FINISH 率 | 0.923 |
| 断言通过率 | 0.808 |
| 工具成功率 | 0.963 |
| 溯源覆盖率 | 0.959 |
| 已溯源 claim | 932 / 972 |
| 疑似幻觉率 | 0.0412 |
| 平均耗时 | 68.128s |

关键单例：

| 场景 | FINISH | 断言 | 平均耗时 | 结果 |
|---|---:|---:|---:|---|
| `q_revenue_diag` | 1.0 | 1.0 | 775.254s | 严格门禁 PASS |
| `q_category_orders` | 1.0 | 1.0 | 677.805s | 溯源覆盖率 1.0 |

更完整的真实评测：

- `docs/progress/eval-dsh-qoder-auto-analyst-q9.md`
- `docs/progress/eval-dsh-qoder-auto-analyst-all26-merged.md`
- `docs/progress/eval-dsh-qoder-auto-analyst-r7.md`
- `docs/progress/eval-dsh-qoder-auto-analyst-all26-merged.json`
- `docs/progress/eval-final-q-revenue-diag.json`

---

## API 与 Harness 端点

主要后端入口：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/health` | 健康检查、LLM 降级状态、数据源 |
| `POST` | `/api/v1/chat/analyze/stream` | SSE 流式分析 |
| `GET` | `/api/v1/analyze/report/viz` | 结构化可视化报告 |
| `GET` | `/api/v1/harness/tools` | 工具注册表 |
| `GET` | `/api/v1/harness/hooks` | Hook 系统 |
| `POST` | `/api/v1/harness/goal-judge` | 独立目标判官 |
| `POST` | `/api/v1/harness/subagents/run` | 子 Agent 运行 |
| `POST` | `/api/v1/harness/subagents/delegate` | 子 Agent 委托 |

完整路由见 `app/api/routes/`。

---

## 配置开关

来自 `app/config.py`，部分关键开关：

| 开关 | 默认 | 说明 |
|---|---|---|
| `AGENT_LOOP_ENABLED` | `true` | 模型驱动单循环 |
| `HARNESS_HOOKS_ENABLED` | `false` | Hook 系统 |
| `TOOL_REGISTRY_EXTENSIONS_ENABLED` | `false` | 声明式工具注册表扩展 |
| `GOAL_JUDGE_ENABLED` | `false` | 独立目标判官 |
| `SUBAGENT_DELEGATION_ENABLED` | `false` | 子 Agent 委托 |
| `ACCEPTANCE_GATE_ENABLED` | 配置化 | 验收门禁 |
| `ACCEPTANCE_GATE_REFLECTION_LINK` | `false` | 验收门禁与 Reflection 联动 |
| `ACCEPTANCE_GATE_BLOCK_ENABLED` | `false` | 门禁升级为 BLOCK |
| `ACCEPTANCE_GATE_STRICT_VALUE_GROUNDED` | `false` | 严格数值溯源 |
| `ACCEPTANCE_GATE_ANY_TOOL_SOURCE` | `false` | 任意工具来源 |
| `VISION_ROUTING_ENABLED` | `false` | 含图输入自动切 vision tier |
| `DIFFICULTY_ROUTING_ENABLED` | `false` | 按复杂度路由模型 tier |
| `NATIVE_TOOL_CALLING_ENABLED` | `false` | 协议层原生工具调用 |
| `PITFALL_MEMORY_ENABLED` | `false` | 教训记忆 |
| `BLIND_REVIEW_ENABLED` | `false` | 盲评 |
| `HANDOFF_COMPRESSION_ENABLED` | `false` | handoff 压缩 |
| `CONTEXT_ACTIVE_COMPRESSION_ENABLED` | `false` | LLM 主动上下文压缩 |
| `AUTO_REPORT_CHARTS_ENABLED` | `true` | Reporter 自动配图 |
| `DATAPREP_ENABLED` | `false` | DeepAnalyze 数据预处理 |
| `PARSESTRUCT_ENABLED` | `false` | DeepAnalyze 半结构化解析 |
| `PDF_EXPORT_ENABLED` | `false` | PDF 导出 |

---

## 测试与评测

### 后端离线

```bash
.venv\Scripts\python.exe -m pytest tests/ -q -k "not test_agent_real"
```

### 单循环专项

```bash
.venv\Scripts\python.exe -m pytest tests/test_agent_loop.py tests/test_agent_loop_mock.py -q
```

### 前端

```bash
cd web
npm run test
npm run build
```

### 真实 LLM 评测

```bash
.venv\Scripts\python.exe -m app.eval.runner --mode real --out docs/progress/eval-real.md --strict
```

---

## 目录结构

```text
app/
├── main.py                         # FastAPI 入口
├── config.py                       # 配置开关
├── api/
│   ├── middleware.py               # 鉴权中间件
│   └── routes/                     # health / chat / export / harness / ...
├── core/
│   ├── agents/data_analyst/
│   │   ├── agent_loop.py           # 模型驱动单循环
│   │   ├── graph.py                # 兼容编排 / 装配层
│   │   ├── nodes.py                # 固定流水线兼容节点
│   │   ├── goal_judge.py           # 独立目标判官
│   │   ├── subagent.py             # 子 Agent 委托
│   │   ├── acceptance_gate.py      # 验收门禁
│   │   ├── caliber.py              # 口径管理
│   │   └── report_viz.py           # 结构化可视化报告
│   ├── harness/
│   │   ├── tool_registry.py        # 声明式工具注册表
│   │   └── hooks.py                # Hook 系统
│   ├── grounding.py                # 数值溯源
│   ├── tools/                      # SQL / Python / 可视化等工具
│   ├── security/                   # 权限 / 脱敏 / 审计 / HITL
│   ├── integrations/mcp_client/    # MCP 客户端
│   └── skills/store.py             # Skills
├── eval/                           # 评测 runner / golden / judge
├── infrastructure/                 # LLM / vectorstore / cache / db / observability
└── models/                         # API 契约

web/                                # React 19 + TypeScript + Vite
├── src/
│   ├── components/                 # Chat / Report / Files / Skills / MCP / Settings
│   ├── lib/api.ts                  # API 类型与封装
│   └── test/                       # Vitest
└── package.json

docs/
├── progress/                       # 评测与进度
├── specs/                          # 实现规格
└── diagrams/                       # 架构图

tests/                              # pytest 离线测试
scripts/                            # 样例库 / 生成脚本
data/                               # 运行期数据
```

---

## 对标与借鉴

本项目借鉴了 Claude Code 风格的 harness 设计，并参考 DeepAnalyze 的自主数据科学能力，但不照搬任何闭源源码：

| 对标能力 | 本项目落地 |
|---|---|
| Tool registry | `app/core/harness/tool_registry.py` |
| Hooks | `app/core/harness/hooks.py` |
| Model-driven loop | `app/core/agents/data_analyst/agent_loop.py` |
| Goal judge | `app/core/agents/data_analyst/goal_judge.py` |
| Subagent | `app/core/agents/data_analyst/subagent.py` |
| Context compaction | `context_active_compression_enabled` |
| Memory / pitfalls | `pitfall_memory_enabled` |
| MCP | `app/core/integrations/mcp_client/` |
| Skills | `app/core/skills/store.py` |
| Permission | 用户、租户、数据权限、HITL、审计 |
| Data prep (DeepAnalyze) | `app/core/tools/data_prep_tool.py` |
| Semi-structured parse (DeepAnalyze) | `app/core/tools/parse_structured_tool.py` |
| PDF export (DeepAnalyze) | `/analyze/export?format=pdf` |

### 不模仿的部分

不为了"像某个工具"而拆掉本项目更有价值的领域护栏：

- 数值溯源
- 口径注册表
- SQL / Python 安全边界
- 验收门禁
- 报告证据导出

### 文档索引

- `docs/AGI借鉴-claude-code-harness.md`
- `docs/AGI借鉴-dsh插件生态.md`
- `docs/优化方案-基于Anthropic七模式.md`
- `docs/开发计划_企业化.md`
- `docs/对标企业级Gap.md`
- `docs/diagrams/agent-flow.svg`
- `docs/diagrams/user-flow.svg`

---

## Roadmap

### 已落地

- [x] 模型驱动单循环
- [x] 通用工具注册表
- [x] Hook 系统
- [x] Goal Judge
- [x] 子 Agent 委托
- [x] 多 Agent 团队协作协议
- [x] 报告强制配图
- [x] 结构化可视化报告
- [x] 数值溯源修复
- [x] 前端 DA Console
- [x] 文件库、技能库、MCP、知识库
- [x] 长任务异步化与进度可观测
- [x] 成本台账与预算告警
- [x] 定时巡检 / 报表调度
- [x] PII 脱敏策略扩展
- [x] 模型路由视觉 fallback
- [x] LLM 主动上下文压缩
- [x] DeepAnalyze 借鉴工具接入（data_prep / parse_semi_structured / PDF）

### 进行中

- [x] 误报率测量与门禁阈值校准（ACCEPT-03 校准矩阵：FP/FN 归零，实测值已写入 `.env`）
- [x] 回归隔离 quarantine（CI quarantine 标记与非阻塞 job 已落地）
- [x] 对抗用例纳入矩阵 eval（`suite=combined`：四态快照 + 对抗 golden 背景合并，gate 收益可测）
- [ ] Switch Matrix 真实 eval（`--mode real` 需 LLM 端点，逐组合真实跑对比）
- [ ] 真实 LLM 全场景评测收敛（需 LLM 端点，先 smoke 后全量）

### 后续方向

- 多 Agent 团队协作协议（轻量 TeamBus 已落地；外部文件/队列协议按需扩展）
- 长任务异步化与进度可观测（已落地；断点重试与跨进程队列仍待生产验证）
- 成本台账与预算告警（已落地；账单导出与费用归因继续增强）
- 定时巡检 / 报表调度（已落地；企业级 cron 编排继续增强）
- PII 脱敏策略扩展（策略注册表已落地；行业规则包继续扩充）
- 模型路由视觉 fallback（`route_for_input` 已落地；视觉输入接入路由调用仍待验证）
- LLM 主动上下文压缩（阈值控制已落地；真实长任务收益仍待端到端评估）

---

## 已知边界

- 真实 LLM 输出仍需持续评估；严格门禁会根据实测误报率决定是否从披露升级为 BLOCK
- Milvus / Redis / PostgreSQL 均为可选基础设施，未配置时自动降级
- Python 沙箱是分析执行边界，不替代业务级权限校验
- 图片分析依赖单独的视觉模型配置
- 多副本容量、长时稳定性仍需生产验证

---

## 贡献与许可

本项目为内部企业级 Agent 项目，欢迎提交 issue 与 PR，但需遵循：

- 每个能力独立开关，默认关闭，灰度推进
- 先补测试钉契约，再改实现
- 领域护栏是核心竞争力，不做替代式重构
- 通用 harness 是地基，领域护栏挂在其上

许可证：内部使用，暂不开放商业分发。

---

<div align="center">

**数据集有边界，结论才有边界。每一步都留下可复核的依据。**

</div>
