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

<p align="center" width="100%">
<img src="docs/images/ui-report.png" alt="report" style="width: 80%; min-width: 300px; display: block; margin: auto;">
</p>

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

- **[2026.12]**: DeepAnalyze-inspired tools landed — `data_prep` (autonomous data preparation) and `parse_semi_structured` (JSON / XML / YAML → tables), plus PDF report export (`weasyprint` / `xhtml2pdf` dual backends).
- **[2026.12]**: Model-driven **agent loop** is now the default entry — the LLM picks the next tool each step; the fixed six-node pipeline remains as a compatible fallback.
- **[2026.12]**: **Tool registry + hook system** shipped. Adding a tool is a one-line registration; audit, DLP, and large-output trimming now live behind hook points instead of hard-coded nodes.
- **[2026.12]**: **Goal judge** and **sub-agent delegation** released — an independent judge reviews "should we stop" to fight early-stopping, and experts run in isolated contexts.
- **[2026.12]**: Real-LLM evaluation converged: **FINISH 0.923, assertion pass 0.808, tool success 0.963, grounding coverage 0.959** over a 26-scenario suite.

## 🖥 Demo

### DA Console (WebUI)

<p align="center" width="100%">
<img src="docs/images/ui-home.png" alt="home" style="width: 80%; min-width: 300px; display: block; margin: auto;">
</p>
<p align="center" width="100%">
Ask a business question; the agent plans, queries, analyzes, and delivers a grounded report.
</p>

- Clone this repo, configure any OpenAI-compatible endpoint, and run:
    ```bash
    uvicorn app.main:app --host 127.0.0.1 --port 8000
    ```
- Open the console at <http://127.0.0.1:8000/ui> — no separate frontend build needed for the bundled UI.

### Run Timeline (Live Execution)

<p align="center" width="100%">
<img src="docs/images/ui-run-timeline.png" alt="run timeline" style="width: 80%; min-width: 300px; display: block; margin: auto;">
</p>
<p align="center" width="100%">
Every tool call streams live: schema discovery → SQL → Python analysis → report.
</p>

### Structured Visualization Report

<p align="center" width="100%">
<img src="docs/images/ui-findings.png" alt="findings" style="width: 80%; min-width: 300px; display: block; margin: auto;">
</p>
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

- **MCP** — `app/core/integrations/mcp_client/` manages external MCP servers
- **Skills** — `app/core/skills/store.py` supports `SKILL.md` folders and zip imports
- **Knowledge base** — BM25 + vector hybrid retrieval, optional rerank, multi-hop splitting, query rewrite, low-confidence fallback
- **File library** — directory tree, upload, preview, download, search, path-escape interception
- **DeepAnalyze tools** — `data_prep` (data preparation) and `parse_semi_structured` (semi-structured → tables), adapted from DeepAnalyze's pipeline

### Visualization Reports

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
  └── hooks.py             hook system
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
│   │   └── hooks.py                # hook system
│   ├── grounding.py                # numeric grounding
│   ├── tools/                      # SQL / Python / viz / data_prep / parse
│   ├── security/                   # permissions / DLP / audit / HITL
│   ├── integrations/mcp_client/    # MCP client
│   └── skills/store.py             # skills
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
