# 从 awesome-dsh-plugin 生态借鉴的 AGI 探索方向

> 数据源：https://github.com/awesome-dsh-plugin/awesome-dsh-plugin
> 生成时间：2026-12-05
> 用途：面向本仓库（Enterprise Data Analyst Agent）的**模式借鉴清单**，不是可直接落地的代码迁移。

## 0. 先说清楚这件事的性质

awesome-dsh-plugin 是 **DeepSeek Harness (dsh) 的插件市场索引**（awesome list，26k+ star），本身不包含运行时代码。dsh 插件体系是 TypeScript/JS 宿主集成，运行环境、工具协议、生命周期都和本仓库的 Python/FastAPI 六节点 pipeline 不同。

所以"借鉴优秀代码"在本项目的语境下应理解为：

1. **借鉴架构模式与产品思路**——每个插件解决的"agent 能力缺口"是通用的，迁移路径清晰；
2. **不做文件级复用**——dsh 插件不能 drop-in 到 Python pipeline；
3. **按本仓库既有约束改造**——配置开关 + fail-open + 中文注释 + ID 前缀。

本仓库已有的能力对应关系（避免重复造轮子）：

| dsh 插件解决的问题 | 本仓库现状 |
| --- | --- |
| 长期记忆 | `long_term.jsonl` + short_term（单文件 JSON，无检索增强） |
| 上下文压缩 | `app/core/memory/compression.py` `ContextCompressor`（规则截断 + 关键数字提取，LLM 路径留空） |
| 第二意见/审阅 | `review.py` + `prompts/data_analyst/reviewer.md`（`review_enabled=False`） |
| 报告结构化 + 图表 | `report_viz.py` + `/analyze/report/viz/{session_id}` |
| 工具集 | 固定 9 个 tool（execute_sql / viz_tool 等） |
| 报告数字/引用一致性 | `sources.trace_coverage` + `gate.py`（E4/04 质量门禁）+ `rigor.py`（E5 统计严谨），仅作用于 findings/evidence 层，**报告 Markdown 正文数字无 lint** |
| 反早停 | 无（依赖模型自律） |
| 模型路由 | **已有** `app/infrastructure/llm/stage_router.py`（stage→tier 分层）+ `model_router.py`（多供应商加权 failover + 熔断） |
| 多次采样 | **已有** `self_consistency.py`（N 次采样投票 + 共识指标） |
| 早停 / 无进展 | **已有** `_stall_after_replan`（连续同 REPLAN 判失败）+ `gate.py` REPLAN/BLOCK |

> 更正记录：初版误判"无模型路由""摘要质量不稳"。核对代码后修正——`stage_router` / `model_router` / `gate` / `self_consistency` / `compression` 均已落地。下文 2.1 / 2.3 已相应降级为"增强"而非"补缺"。

---

## 1. 强烈推荐（高相关 + 低改造成本）

### 1.1 报告产物 lint gate：`zjukop3/dsh-verify-kit`  **[已落地]**

**插件做什么**：提供 citelint（引用检查）/ numberlint（数字一致性）/ tablelint（表格规范）/ hashcheck 四类 hygiene 检查。

**为什么对本项目高相关**：我们的 Reporter 生成含数值、来源、表格的中文报告，但目前没有"定稿前对数字和引用做机械校验"这一道门。`sources.trace_coverage` 只回答"证据有没有覆盖"，不回答"报告里出现的 12.3% 是否真的在 Execute 阶段查到过"。

**落地方案**：
- 新增 `verify_lint.py`：在 `report.py` 定稿前跑一次机械校验
  - `number_lint(report_md, evidence_rows)`：提取报告中所有数字，逐一在 `_report_evidence` 里查找是否存在；未命中的打 `warning` 不阻断
  - `citation_lint(report_md, sources)`：检查每个 `[来源 N]` 标记是否指向真实查询
- 配置开关：`report_lint_enabled=True`，fail-open（lint 异常时跳过，不阻塞报告生成）
- 结果挂到 `/analyze/report/viz/{session_id}` 的 `lint` 字段
- ID 前缀：`LINT/01`、`LINT/02`

**预估工作量**：0.5 天，纯 Python 标准库 + 正则即可。

**实际落地（2026-12-05）**：
- 新增 `app/core/agents/data_analyst/verify_lint.py`：`lint_report()` + `run_lint()`
- 挂接点：`nodes.run_reporter` 图表嵌入之后，结果写`state.metadata["report_lint"]`
- 低置信度（rate < 0.5）自动追加到 `state.metadata["warnings"]`
- 开关：`report_lint_enabled=True`（默认开，fail-open）
- 测试：`tests/test_verify_lint.py` 10 passed（含容差/千分位/代码块豁免/空报告 rate=None）

---

### 1.2 失败/纠正教训库：`baizhu66018/dsh-pitfall-memory` + `caimc21069065-prog/dsh-reflect`  **[已落地 · MEM/02]**

**插件做什么**：捕获工具失败和用户纠正，按规则分类，注入到后续 turn 的系统提示里。

**为什么高相关**：本仓库 Agent 在 Reflect 节点已经会反思，但**反思结论不沉淀**。同一个 SQL 错误模式（如某张表的字段名拼错、某个时间字段单位是秒不是毫秒）可能在跨 session 反复出现。

**落地方案**：
- 扩展现有 `long_term.jsonl`，每条记录加 `kind` 字段：`"preference" | "fact" | "pitfall"`
- 在 `execute.py` / `analyze.py` 的 except 分支里调 `record_pitfall(tool, error_pattern, resolution)`
- Planner 系统提示组装时，按当前任务关键词召回相关 pitfall（IDF 或 BM25 简单打分即可）
- 配置开关：`pitfall_memory_enabled=False`（默认关，开启后跨 session 沉淀）
- ID 前缀：`MEM/01`

**预估工作量**：1 天。

**实际落地（2026-12-05）**：
- 新增 `app/core/agents/data_analyst/pitfall.py`（`MEM/02`）：
  - `build_pitfall(tool, error)`：纯函数，按 `classify_error` 把错误归类为
    `RETRYABLE` / `NON_RETRYABLE`，产出 `{"type":"lesson","category":"tool_pitfall",
    "tool","error_class","error_sample","ts"}` 记忆条目（沿用现有 `type=lesson`
    schema，scoring.py 已给 lesson 重要度 1.0，无需改 scoring）。
  - `record_tool_failure(tool, error, tenant)`：挂接在 `nodes._run_one_step`
    每个 step 的结果归并之后（**Reflection 之前**，弥补 `_persist_lessons`
    只看整轮成败的盲区）；fail-open。
  - `recall_pitfalls(tool, limit, tenant)`：经 `long_term.recent_lessons` 读回
    后按 `category=tool_pitfall` 过滤，可按 tool 收窄；fail-open 返回 `[]`。
  - 开关：`pitfall_memory_enabled=False`（默认关，避免污染长期记忆）。
- 测试：`tests/test_pitfall.py` 7 passed（分类 / 空错误 / 默认关 / 开启写入 /
  按 tool 过滤召回 / fail-open）。
- 与原方案的差异：未新增 `kind` 字段，复用 `type=lesson` + `category=tool_pitfall`
  二级分类；`ID` 前缀取 `MEM/02`（`MEM/01` 保留给上游 `execution_failure /
  llm_degradation` 教训）。
- **召回通道（读写闭环，2026-12-05 补齐）**：`run_planner` 在 `pitfall_memory_enabled=True`
  时召回最近 3 条 pitfall（`recall_pitfalls`），注入 `task_context["known_pitfalls"]`
  作为 Planner 的避坑提示（只带 tool+error_class，不堆原始 error 串）。fail-open：
  召回失败不影响规划。至此 pitfall 从"只写不读"变为**读写闭环**——工具失败立即沉淀，
  Planner 下轮规划可见。测试补至 8 passed（新增开关关时召回返回空）。

---

### 1.3 反早停 guard：`pf-sjtu/dsh-early-stop-guard` + `nlflora/dsh-empty-turn-guard`  **[已有，无需重复实现]**

**插件做什么**：检测模型在多步任务里"提前收工"或"空转一轮"，主动注入提醒。

**为什么高相关**：本仓库 Agent 在 `plan → execute → reflect` 循环里，遇到 LLM 偷懒（直接跳到 Report，没真跑 SQL）或 Reflect 空转时没有兜底。`sources.trace_coverage < 1.0` 已经是一个信号，但目前只写进 report，不驱动重试。

**核实结果（2026-12-05）**：现有代码已有三重覆盖，无需新增：
1. `_stall_after_replan`（`graph.py`）：连续同计划 + 同目标 REPLAN 达 2 次判 FAILED
2. `gate.py` E4/04 质量门禁：BLOCK/REPLAN 严重度已含"必然错的结论抬到 REPLAN 去修"
3. `rigor.py` E5 统计严谨：因果措辞无检验 → 强制标注

**结论**：P0-1.3 从清单里移除，改为参考条目。反早停需求已满足。

---

## 2. 值得做（中等改造成本，能力跃升明显）

### 2.1 上下文压缩换成"手写 handoff note"：`zirscard/dsh-context-extract` + `brunhildzhou/dsh-context-zip`  **[已落地 · CTX/01]**

**插件做什么**：不用 LLM 做摘要压缩，而是让模型**自己写一份 handoff note**（固定五段结构：目标/已做/发现/下一步/风险），然后清空原上下文，只保留这份 note。

**为什么相关**：本仓库 `context_compression_enabled` 现在用的是内置摘要器，长任务里摘要质量不稳。换成 handoff note 结构化模板，能显著降低 Reflect 阶段"失忆"概率。

**落地方案**：
- 改 `context_compression.py`（如果存在）或 plan 上下文构造函数：超过 token 阈值时切换到 handoff 模式
- handoff note 模板放进 `prompts/data_analyst/handoff.md`
- 配置开关：`handoff_compression_enabled=False`
- ID 前缀：`CTX/01`

**预估工作量**：1.5 天，需要 prompt 调优。

**实际落地（2026-12-05）**：
- 新增 `app/core/agents/data_analyst/handoff.py`（`CTX/01`）：
  - `build_handoff_note(state)`：纯函数，从 state 真实字段（`plan.goal` /
    `tool_results` / `analysis.findings` / `reflection.replan_objectives` /
    `reflection.missing_evidence`）抽五段：**目标 / 已做 / 发现 / 下一步 / 风险**。
    兼容 Pydantic 对象与 dict 两种 finding 形态；缺什么留空段，不硬凑。
  - `render_handoff_block(sections)`：空段跳过，全空返回空串。
- 挂接点（非破坏性）：
  - graph 主循环在 `_compress_context` 之后，若 token 仍 > `context_max_tokens ×
    handoff_trigger_ratio(0.6)` 则生成 note 写入 `state.metadata["handoff_note"]`；
  - `run_planner` 组装 `task_context` 时把 `note.markdown` 注入为 `handoff_note` 键，
    作为 REPLAN"继续做"的显式锚点。
  - **与原方案的关键差异**：**不清空/删除任何 state 字段**。dsh 原版是"清空上下文只留
    note"，但本仓库六节点 pipeline 共享同一 state，清空会破坏 evidence trace 与
    Reporter 溯源。这里走增量路径：note 只是额外提示，主链路读不到它时行为完全不变。
- 开关：`handoff_compression_enabled=False`（默认关），且仅在
  `context_compression_enabled=True` 时生效（handoff 是压缩的补强，不是替代）。
- 测试：`tests/test_handoff.py` 8 passed（五段齐全 / 失败步骤不算已做 /
  missing_evidence 进下一步 / 空 state 不编造 / 风险回退 plan / render 空段跳过 /
  全空返回空串 / 生成不改 state）。

---

### 2.2 工具渐进披露（Tool Drawer 模式）：`zyd232/dsh-tool-drawer`  **[已落地 · TOOL/01]**

**插件做什么**：常用工具放"桌面"，其余按需从"抽屉"取。

**为什么相关**：本仓库固定 9 个 tool 全量挂给 Planner，长 system prompt 既费 token 又让小模型选择困难。可以按 Planner 输出的任务类型**动态装配 tool 列表**。

**落地方案**：
- 在 `planner_native.py` 或 plan 节点构造 tools 列表时，加 `tool_drawer.py`：
  - 核心 tool 常驻：`understand_intent`、`execute_sql`、`reflect`、`report`
  - 条件 tool 按需：`viz_tool`（仅当任务含"图/可视化"关键词）、`hypothesis_test`（仅当任务含"检验/对比"）
- 配置开关：`tool_drawer_enabled=False`
- ID 前缀：`TOOL/01`

**预估工作量**：1 天。

**实际落地（2026-12-05）**：
- 新增 `app/core/agents/data_analyst/tool_drawer.py`（`TOOL/01`）：
  - `CORE_TOOLS`：常驻"桌面"（`schema_search` / `knowledge_search` /
    `dataset_profile` / `sql_query` / `freeform`），覆盖"理解 schema → 取数 → 提炼"主干。
  - `CONDITIONAL_TOOLS`：条件"抽屉"，按关键词触发（`visualization` ← 图/画/柱状/趋势…；
    `python_analysis` ← 检验/显著性/回归/建模…）。
  - `open_drawer(query, tools)`：纯函数，核心常驻 + 条件命中才上桌 +
    非条件非核心工具（如 `image_analyze`）原样保留（不越权过滤）。
  - `drawer_report(query, before)`：返回收起清单与触发关键词，写
    `state.metadata["tool_drawer"]` 便于排障。
- 挂接点：`run_planner` 内置路由块之后、**MCP 合并之前**——drawer 只管内置工具，
  不误伤外部工具；未路由时主动写回 `available_tools`（否则 native planner 会自行取全量，
  drawer 等于没生效）。fail-open：异常回退全量。
- **与现有路由的关系**：叠加不替换。`select_tools_for_planner`（INTERVIEW/01 ③，
  TF-IDF 相似度）先跑，`open_drawer` 在其结果上再收一层规则触发。两者都关/未触发时工具集不变。
- 开关：`tool_drawer_enabled=False`（默认关）。
- 测试：`tests/test_tool_drawer.py` 12 passed（核心常驻 / 条件命中上桌 / 未命中收起 /
  非条件工具透传 / 空查询全收 / 去重 / 保序 / drawer_report None 与收起 / 开关默认关）。

---

### 2.3 模型路由（含视觉 fallback）：`ZI-LV68/dsh-deepseek-model-router` + `Yukikaze-Ai/dsh-ladder-superagents`  **[已落地 · ROUTE/01 · 视觉 fallback]**

**插件做什么**：前者按输入含图自动路由到 vision 模型；后者按任务难度 1-10 选不同档位模型，失败自动降级。

**为什么相关**：本仓库目前是单模型。企业场景下：
- Understand / Report 阶段用强模型
- Execute 阶段 SQL 生成可用便宜模型
- 含图片输入时切 vision
- Reflect 阶段可用推理模型

**实际落地（2026-12-05 · 视觉 fallback 部分）**：
- 扩展 `app/infrastructure/llm/stage_router.py`：`STAGE_MODEL_TIER` 新增 `vision` /
  `image_analyze` → `"vision"` tier，三档（light / heavy / vision）复用现有
  `_tier_providers` 过滤逻辑，不引入新调度器。
- 新增纯函数 `_resolve_tier(settings, stage)`：`vision_routing_enabled=False`（默认）
  时 vision 请求回退 heavy tier（与改造前完全一致，向后兼容）；开启时归 vision 池。
- `StageLLM.vision()` 改走 `_resolve_tier`：vision tier 未配置时仍回退 heavy →
  legacy，不崩、不打断多模态主路径。
- `RouterLLM.vision` 已天然支持多模态，vision tier 池可直接调用，无需改底层。
- 开关：`vision_routing_enabled=False`（默认关）。开启后 `llm_routes` 可声明
  `tier=vision` 条目（如便宜的 qwen-vl），vision 请求与纯文本 heavy 池解耦。
- 测试：`tests/test_vision_routing.py` 8 passed（开关默认关 / 关时走 heavy /
  开 + 配 vision 池走 vision / 开 + 未配回退 heavy / 开 + heavy 也无回退 legacy /
  `_resolve_tier` 纯函数行为）。既有 `tests/test_stage_llm.py` vision 用例不破。

**尚未落地的 ROUTE 部分**（按任务难度 1-10 选档 / Reflect 阶段切推理模型）：
需要 `input_meta` 进路由决策 + 更多 tier 档位，留作后续增强。

---

### 2.4 报告评审对比：`HanYu-me/dsh-sider-task-reviewer` + `bycall/dsh-answer-reviewer`  **[本仓库已完整 · REV/01]**

**插件做什么**：每轮用独立模型审阅主模型输出，给出结构化问题清单。

**为什么相关**：本仓库已有 `review.py`（第二意见 Agent），但可以对比这几个 dsh 插件的**审阅维度设计**（事实性 / 完整性 / 逻辑一致性 / 可执行性）来补强 reviewer prompt。

**落地方案**：
- 改 `prompts/data_analyst/reviewer.md`，显式列出四个审阅维度 + 输出 JSON schema
- 不需要新代码，只改 prompt
- ID 前缀：`REV/01`

**预估工作量**：0.5 天。

**核对结论（2026-12-05）**：本轮先读了 `prompts/data_analyst/reviewer.md` 与
`review.py`，发现四维度（+ 置信校准共 5 项）与 JSON schema、fail-open
解析、Markdown 渲染、`review_enabled=False` 开关均已落地（`REV/01`）。无缺口，
无需改动，仅在此标注避免后续重复动工。

---

### 2.6 盲评（blind review）：`bycall/dsh-answer-reviewer` 的强化版  **[已落地 · REV/02]**

**插件做什么**：独立审阅者只看输入不看主模型输出，先写自己的答案再对比，
暴露主模型"漏说了什么"。

**为什么相关**：`REV/01` 让评审员对着主报告挑刺，口径会被报告带跑——它擅长
发现"说错了什么"，不擅长发现"该说而没说"。盲评只喂 evidence，让评审员独立
给第二意见，再与主报告对比，补的是 `missed_signal` 这一维度。

**实际落地（2026-12-05）**：
- `app/core/agents/data_analyst/review.py` 新增：
  - `run_blind_review(state)`：只把 `evidence` 装进 payload，
    `payload["report"]=""`、`payload["blind"]=True`；命中 mock LLM 或无 evidence
    直接返回 None；fail-open。
  - `render_blind_review_block(blind)`：渲染 `## 盲评（Blind Review · 仅证据）`
    Markdown 小节，含"独立发现"与"补充建议"。
  - 复用现有 `_parse_review` + `_report_evidence`，不引入第二套解析。
- 挂接点：`nodes.run_reporter` 在 `REV/01` 块之后，结果写
  `state.metadata["blind_review"]` 并追加到 `state.report` 末尾。
- 开关：`blind_review_enabled=False`（默认关），且**必须**同时
  `review_enabled=True`（盲评是评审的强化，不替代评审）。
- 测试：`tests/test_blind_review.py` 7 passed（默认关 / 需 review_enabled /
  mock 跳过 / 无 evidence 跳过 / payload 不含 report / LLM 异常 fail-open /
  render_block）。

---

### 2.5 执行阶段失败熔断 + 验收证据门禁：`FenrirCait/dsh-fail-guard` + `bpc-oss/dsh-verification`  **[已落地]**

**插件做什么**：
- fail-guard：同一工具连续失败 N 次直接停，不让 planner 反复生成同类坏调用。
- verification：每条结论的证据必须能 resolve 到一次成功工具调用，否则强制披露。

**为什么对本项目高相关**：
- 本仓库 executor 有"依赖失败占位"兜底，但管不到"同工具反复独立失败"——planner 连发
  5 条同方言写错的 SQL，每条都会跑一次真实执行、失败一次、Reflection 再花一轮重试，
  整条流水线在同一个坑里烧预算。
- `sources.unresolved_numeric_claims` 已经能列出未溯源的数值 evidence，但**只返回字符串
  列表**，Reflection 看不到结构化结果、Reporter 也不主动披露，线上出问题只能翻日志。

**实际落地（2026-12-05）**：
- 新增 `app/core/agents/data_analyst/fail_guard.py`（`GUARD/01`）：
  - `observe_step` / `tripped_tool` / `last_error_of` 三个纯函数
  - 挂接点：`_executor_all_steps` 波次循环 + 波内即时判定（防同波内多步同工具继续撞）
  - metadata 落点：`state.metadata["fail_guard_triggered"]`
    = `{tool, count, last_error, remaining_steps}`
  - 开关：`fail_guard_max=3`（0 = 关闭）
- 新增 `app/core/agents/data_analyst/acceptance_gate.py`（`ACCEPT/01`）：
  - `audit_findings` 返回 `{total, passed, failed[], numeric_claims, traced_claims, coverage}`
  - `disclosure_note` 生成一条面向 `quality_notes` 的披露文本
  - 挂接点：`run_analyst` 出口，`auto_trace` 之后
  - 复用同一 `resolve_sql_source` 底层判定（不出现两套真值）
  - 开关：`acceptance_gate_enabled=False`（默认关，避免误伤）
- 测试：`tests/test_fail_guard.py` 8 passed、`tests/test_acceptance_gate.py` 6 passed
  （覆盖正常 / 边界 / 异常 fail-open / 开关关 / Analyst 出口接入）
- **ACCEPT/01 +：验收门禁 → Reflection 决策联动（2026-12-05）**
  - 开关：`acceptance_gate_reflection_link=False`（默认关，仅在 `acceptance_gate_enabled=True` 时生效）
  - 挂接点：`run_reflection` payload 构建之后、LLM 调用之前，读取 `metadata["acceptance_gate"]`
  - 行为：audit.failed 非空时，把前 5 条 gap 注入 `payload["acceptance_gaps"]`，
    让 Reflection LLM 看见未溯源的数值结论，由它决定 REPLAN 还是 PASS
  - 不重跑 audit（只读 metadata，避免两套真值）；fail-open：metadata 缺失或结构异常只记
    `acceptance_gate_link_error`，不打断 reflection
  - 测试：`tests/test_acceptance_gate_link.py` 5 passed（默认关 / 仅外层开关不注入 /
    两开关都开 + failed 注入 / 两开关都开 + 全 passed 不注入 / fail-open 无 metadata）

**还可借鉴的**：
- 熔断阈值按工具分档（`http_fetch` 容忍度低于 `sql_query`）——需先积累真实运行数据再定档。
- 熔断后自动降级到备份工具（目前只是停）——需先有备份工具注册表。
- ~~Reflection 决策直接吃 `acceptance_gate` 结果~~ → **已落地（ACCEPT/01 +，见上）**；
  下一步可看默认关状态下的误报率，再决定是否收紧到 BLOCK。
- 每条 finding 的"验收等级"（强证据 / 弱证据 / 无证据）——需扩展 Evidence schema。

**暂不引入的原因**（针对可借鉴部分）：
- 核心熔断 + 验收披露 + Reflection 决策联动（ACCEPT/01 +）已落地。
  分档 / 降级需要先积累真实运行数据再定档位。

---

## 3. 暂缓（强相关但需前置条件）

### 3.1 跨 session 图记忆：`adoresever/graph-memory` + `Chess12333/dsh-ming-graph`

**插件做什么**：把跨 session 记忆存成有类型节点的图（TASK/SKILL/ENTITY），边必须说明关联理由。

**为什么暂缓**：本仓库 `long_term.jsonl` 还没充分用起来，先做 1.2（pitfall memory）把"写"和"读"打通，再考虑升级成图结构。

---

### 3.2 本地 RAG 知识库：`Breeze136/dsh-kb-rag` + `135642-163/dsh-knowledge-base`

**插件做什么**：把本地 PDF/Office/Markdown 灌进 SQLite + 向量库，提供 `kb_search` 工具。

**为什么暂缓**：本仓库定位是企业数据分析，不是通用文档问答。如果未来加"指标口径手册查询"需求，再考虑引入。

---

### 3.3 报告文档格式化：`Romebody/dsh-docx-format` + `sharework-ai/dsh-docwright`

**插件做什么**：把生成的报告按"公文/红头文件/技术文档"等模板输出 docx。

**为什么暂缓**：本仓库已有 Markdown 报告 + `/analyze/report/viz` 结构化端点，前端可自由渲染。docx 导出属于增值功能，等用户提需求再做。

---

## 4. 推荐落地顺序

按"风险 × 价值 × 工作量"排序，建议接下来 4 个迭代周期做：

| 优先级 | 项 | 工作量 | 风险 |
| --- | --- | --- | --- |
| P0 | 1.1 报告 lint gate | 0.5d | 低（fail-open） **[已落地]** |
| ~~P0~~ | ~~1.3 反早停 guard~~ | — | 已有三重覆盖，移除 |
| P1 | 2.5 执行失败熔断 | 0.5d | 低（fail-open） **[已落地]** |
| P1 | 2.5 验收证据门禁 | 0.5d | 低（默认关） **[已落地]** |
| P1 | 1.2 pitfall 记忆（MEM/02） | 1d | 中（涉及长期记忆 schema） **[已落地]** |
| P1 | 2.4 reviewer prompt 补强（REV/01） | 0.5d | 低（只改 prompt） **[已完整，无需改动]** |
| P1 | 2.6 盲评 blind review（REV/02） | 0.5d | 低（默认关 + fail-open） **[已落地]** |
| P2 | 2.2 tool drawer（TOOL/01） | 1d | 中（改 Planner 装配） **[已落地]** |
| P2 | 2.1 handoff 压缩（CTX/01） | 1.5d | 中（非破坏性注入） **[已落地]** |
| P3 | 2.3 模型路由（视觉 fallback） | 0.5d | 低（默认关 + 向后兼容） **[已落地 · ROUTE/01]** |
| P3 | 2.5 验收门禁 → Reflection 决策联动 | 0.5d | 低（默认关，复用外层开关） **[已落地 · ACCEPT/01 +]** |
| P3 | 3.1 图记忆 | 3d+ | 高（schema 重构） |

P0 两项加起来一天，能立刻把"报告数字可信度"和"Agent 不偷懒"两件事补上，是 ROI 最高的起点。

---

## 5. 没采纳的方向（避免过度设计）

下面这些插件方向看了但不建议现在做：

- **多 agent 编排框架**（`Yukikaze-Ai/dsh-ladder-superagents` 完整版）：本仓库六节点 pipeline 已经是固定编排，引入动态多 agent 会破坏现有 graph 拓扑
- **语音/浏览器/远程控制**类插件：与数据分析场景无关
- **主题/UI 增强**：不在后端 scope
- **复杂 RAG + 向量库**（Qdrant / Chroma / Mem0）：本仓库 SQL 数据源本身就是结构化查询，再加向量库会让架构臃肿

---

## 6. 落地约束（与本仓库既有规范一致）

所有借鉴项落地时必须遵守：

1. **配置开关**：所有新行为默认关闭或 fail-open，不影响现有测试
2. **中文注释 + ID 前缀**：`LINT/xx`、`MEM/xx`、`GUARD/xx`、`CTX/xx`、`TOOL/xx`、`ROUTE/xx`、`REV/xx`
3. **不引入新重依赖**：优先标准库 + 现有 fastapi/pydantic/httpx
4. **测试覆盖**：每个新模块至少 3 个用例（正常 / 边界 / 异常 fail-open）
5. **文档同步**：更新 `docs/对标企业级Gap.md`，新增 D6x 条目

---

## 附：本仓库已有能力 vs. dsh 生态对照

| 能力维度 | dsh 生态代表插件 | 本仓库对应 | 差距 |
| --- | --- | --- | --- |
| 证据纪律 | dsh-a-hallucination | `sources.trace_coverage` | 缺报告数字 lint |
| 第二意见 | dsh-answer-reviewer | `review.py`（REV/01 四维度 + REV/02 盲评） | 已补齐 |
| 验证 gate | dsh-verify-kit | 无 | **P0 缺口** |
| 长期记忆 | dsh-engram / dsh-pitfall-memory | `long_term.jsonl` + `pitfall.py`（MEM/02） | pitfall 分类 + 召回已补齐 |
| 上下文压缩 | dsh-context-zip | `context_compression_enabled` + `handoff.py`（CTX/01） | 截断 + handoff note 已补齐 |
| 工具渐进披露 | dsh-tool-drawer | `tool_drawer.py`（TOOL/01）+ `routing.py` | 已补齐（规则触发叠加语义路由） |
| 模型路由 | dsh-deepseek-model-router | `stage_router.py` 三档（ROUTE/01 视觉 fallback 已落地） | 已补齐（vision tier） |
| 反早停 | dsh-early-stop-guard | 无 | **P0 缺口** |
| 失败熔断 | dsh-fail-guard | `fail_guard.py`（GUARD/01） | 已补齐 |
| 验收门禁 | dsh-verification | `acceptance_gate.py`（ACCEPT/01 + reflection 联动） | 已补齐 |
| 报告可视化 | dsh-reply-visual | `report_viz.py` + `/analyze/report/viz` | 已补齐 |
| 异步任务 | （dsh 原生） | `POST /analyze/async` | 已补齐 |
