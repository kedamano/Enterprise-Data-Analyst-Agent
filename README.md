# 企业数据分析智能体 · DA Console

Enterprise Data Analyst Agent 是一个面向企业数据分析场景的 Agent harness。它把业务问题转换为可追踪、可验证、可交付的数据分析结果，覆盖：

- 模型驱动的单循环 Agent：由模型决定下一步调用什么工具、何时完成
- 声明式工具注册表与 Hook 系统
- SQL 安全、Python 沙箱、数据权限、HITL 与审计
- 数值溯源、口径管理、验收门禁、Reflection 质量门禁
- MCP、Skills、知识库、文件库
- 结构化可视化报告与交互式图表
- React 前端 DA Console

> 当前主分支默认启用 `agent_loop_enabled=True`。新能力通过配置开关灰度推进，默认关闭的能力不影响既有离线流水线。

---

## 核心能力

### 模型驱动单循环

`app/core/agents/data_analyst/agent_loop.py` 是当前主分析入口。它不再由固定六节点顺序写死，而是让模型在循环中自主选择下一步工具，并围绕以下约束收敛：

- 工具调用：`complete_with_tools` / `TOOL_REGISTRY`
- 任务分解：模型可逐步生成计划并调用工具
- 停止判断：`goal_judge` / Reflection / 收敛尾部检查
- 失败恢复：`best_effort_report`、重规划、上下文压缩

### 工具注册表与 Hook

- `app/core/harness/tool_registry.py`：声明式工具注册表，加工具只改一处
- `app/core/harness/hooks.py`：Hook 事件系统，用于审计、脱敏、大输出裁剪等横切能力
- `app/core/agents/data_analyst/goal_judge.py`：独立目标判官，降低提前停止风险
- `app/core/agents/data_analyst/subagent.py`：子 Agent 委托机制

### 企业级护栏

- `app/core/grounding.py`：三层数值溯源（直接、单位换算、同步骤派生）
- `app/core/agents/data_analyst/acceptance_gate.py`：验收门禁与 Reflection 联动
- `app/core/agents/data_analyst/caliber.py`：口径注册表与可比性检查
- `app/core/tools/sql_tool.py`、`sql_precheck.py`、`sql_ast_guard.py`：只读 SQL 与 AST 防护
- `app/core/security/`：用户、租户、数据权限、脱敏、DLP、审计、HITL
- `app/core/integrations/mcp_client/`：MCP 客户端
- `app/core/skills/store.py`：Skills
- `app/core/filestore.py`：文件库

### 可视化报告

- Reporter 定稿后基于真实查询结果自动生成图表
- `GET /api/v1/analyze/report/viz` 返回结构化可视化数据
- 前端支持 ECharts/Recharts 交互式渲染

---

## 快速开始

### 1. 后端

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

### 2. LLM 配置

复制 `.env.example` 为 `.env`，配置：

```dotenv
LLM_API_KEY=your-key
LLM_BASE_URL=https://your-openai-compatible-endpoint/v1
LLM_MODEL=your-model
```

### 3. 启动

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/ui>。

### 4. 前端

```bash
cd web
npm install
npm run dev
npm run build
npm run test
```

---

## API 与 Harness 端点

主要后端入口：

- `GET /api/v1/health`
- `POST /api/v1/chat/analyze/stream`
- `GET /api/v1/analyze/report/viz`
- `GET /api/v1/harness/tools`
- `GET /api/v1/harness/hooks`
- `POST /api/v1/harness/goal-judge`
- `POST /api/v1/harness/subagents/run`
- `POST /api/v1/harness/subagents/delegate`

完整路由见 `app/api/routes/`。

---

## 配置开关

来自 `app/config.py`，部分关键开关：

- `agent_loop_enabled=True`
- `harness_hooks_enabled=False`
- `tool_registry_extensions_enabled=False`
- `goal_judge_enabled=False`
- `subagent_delegation_enabled=False`
- `acceptance_gate_enabled`
- `acceptance_gate_reflection_link`
- `acceptance_gate_block_enabled`
- `acceptance_gate_strict_value_grounded`
- `acceptance_gate_any_tool_source`
- `vision_routing_enabled`
- `difficulty_routing_enabled`
- `native_tool_calling_enabled`
- `pitfall_memory_enabled`
- `blind_review_enabled`
- `handoff_compression_enabled`
- `context_active_compression_enabled`
- `auto_report_charts_enabled`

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

## 真实评测证据

最近一组真实 LLM 评测（`q_category_orders`，qoder/auto）：

- FINISH 率: 1.0
- 断言通过率: 1.0
- 平均耗时: 677.805s
- 溯源覆盖率: 1.0（50/50）
- 疑似幻觉率: 0.0

更完整的真实评测报告见：

- `docs/progress/eval-dsh-qoder-auto-analyst-q9.md`
- `docs/progress/eval-dsh-qoder-auto-analyst-all26-merged.md`
- `docs/progress/eval-dsh-qoder-auto-analyst-r7.md`

---

## 目录结构

```text
app/
├── main.py                         # FastAPI 入口
├── config.py                       # 配置开关
├── api/routes/                     # API 路由
├── core/
│   ├── agents/data_analyst/
│   │   ├── agent_loop.py           # 模型驱动单循环
│   │   ├── graph.py                # 兼容编排
│   │   ├── nodes.py
│   │   ├── goal_judge.py           # 独立目标判官
│   │   ├── subagent.py             # 子 Agent 委托
│   │   ├── acceptance_gate.py
│   │   ├── caliber.py
│   │   └── report_viz.py
│   ├── harness/
│   │   ├── tool_registry.py        # 声明式工具注册表
│   │   └── hooks.py                # Hook 系统
│   ├── grounding.py                # 数值溯源
│   ├── tools/                      # SQL / Python / 可视化等工具
│   ├── security/                   # 权限 / 脱敏 / 审计 / HITL
│   ├── integrations/mcp_client/    # MCP 客户端
│   └── skills/store.py             # Skills
├── eval/                           # 评测 runner / golden / judge
├── infrastructure/                 # LLM / vectorstore / cache / db
└── models/

web/                                # React 19 + TypeScript + Vite
├── src/components/
├── src/lib/api.ts
└── package.json

docs/
├── progress/                       # 评测与进度
├── specs/                          # 实现规格
└── diagrams/

tests/                              # pytest 离线测试
scripts/                            # 样例库 / 生成脚本
data/                               # 运行期数据
```

---

## 已提交的近期演进

- 模型驱动单循环：模型决定下一步工具，不再写死固定六节点
- 通用工具注册表：统一声明式工具接入
- Hook 系统：横切能力解耦
- Goal Judge：独立停止判定
- 子 Agent 委托：第二意见、专家子任务
- 报告强制配图与结构化可视化报告
- 数值溯源修复：合法派生值不再被误判
- Schema discovery 语义钉住
- 前端 DA Console：搜索、树状文件库、执行流展示、现代化 UI

---

## 已知边界

- 真实 LLM 输出仍需持续评估；严格门禁会根据实测误报率决定是否从披露升级为 BLOCK
- Milvus / Redis / PostgreSQL 均为可选基础设施，未配置时自动降级
- Python 沙箱是分析执行边界，不替代业务级权限校验
- 图片分析依赖单独的视觉模型配置
