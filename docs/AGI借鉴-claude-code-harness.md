# 从 Claude Code harness 生态借鉴的 AGI 对标差距与落地路线

> 三个被提及的仓库（按性质区分，别混为一谈）

| 仓库 | 性质 | 对本项目价值 |
|---|---|---|
| `claude-code-best/claude-code` | 反编译还原的**可运行发行版**（TypeScript，23.6k★）。非官方源码，代码为压缩产物还原 | 架构**可读但不可移植**（JS↔Python 跨栈 + 反编译质量存疑）；只能当"架构参考书"读，不能抄代码 |
| `shareAI-lab/learn-claude-code` | **教学版 agent harness**（Python，81.5k★），17 个渐进 lesson 从 0 造一个 Claude Code 等价 harness | **最高价值**。Python 同栈、每个能力独立可运行、作者明确"借鉴 Claude Code 设计" |
| `Alishahryar1/free-claude-code` | 多 harness 的**免费额度网关/白嫖通道**（Python，78.6k★） | 架构价值≈0（是 LLM provider 代理），与 agent 能力无关。**不借鉴** |

> 核心心智模型（learn-claude-code 反复强调，也和 Anthropic 七模式一致）：
> **Agency 来自模型训练，不来自代码编排。我们造的是 harness（载具）**：
> `Harness = Tools + Knowledge + Observation + Action Interfaces + Permissions`。

**结论（一句话）**：本项目在**数据分析领域 harness 的"质量护栏"上已超过教学 harness**
（grounding/溯源/验收门禁/sql_ast_guard/口径注册表/HITL 都比 s03 强），但在**通用 agent
harness 的"骨架能力"上有系统性缺口**——工具接口规范化、上下文压缩、子任务独立上下文、
goal loop 独立停止判官、后台任务、cron 调度。下面逐 lesson 对标。

---

## 一、逐 lesson 对标差距表

状态口径：**✅ 已有**（本项目已落地等价能力）/ **⚠️ 部分**（有雏形但缺关键机制）
**/ ❌ 缺**（整体缺失）。

| lesson | Claude Code / harness 能力 | 本项目现状 | 状态 | 差距与可借鉴点 |
|---|---|---|---|---|
| s01 agent_loop | 单循环 `while: LLM→tool→observe` | 有，但是**六节点固定流水线**（context→planner→executor→analyst→reflection→reporter），非单一通用循环 | ⚠️ | 不必改架构（领域流水线是合理特化）。可借鉴：把"节点间回流"统一成 s01 的 `while + 终止条件`心智，降低 replan 特判的复杂度 |
| s02 tool_use | 统一工具接口：`name→handler(args)→result`，加工具只加一行 | 9 个工具散在 `nodes.py`/`tool_drawer.py`/`specs.py`，**无统一 `TOOL_REGISTRY`**；`complete_with_tools` 已有但工具注册非声明式 | ⚠️ | **高价值**：抽一个声明式 `TOOL_REGISTRY`（name→{handler, schema, permission}），让"加一个工具只加一行"成立。当前加工具要改 4-5 处 |
| s03 permission | `check_deny_list → check_rules → ask_user` 三段式，**执行前**判权限 | 有 HITL（`hitl.py`，fail-closed + token + 审计，**比 s03 严谨**）+ 只读守卫 + AST 守卫 + 导出白名单 | ✅ | 已超教学版。唯一可借鉴：s03 把权限判**内联在 agent loop 里**（每步统一入口），本项目权限散在各工具内部。可选：抽统一 `permission_gate(tool, args)` 入口 |
| s04 hooks | `register_hook(event, cb)`，**挂在循环上不写进循环** | 无通用 hook 系统。大输出裁剪、日志、context 注入都**硬编码**在各节点 | ❌ | **高价值**：引入 hook 点（`pre_tool`/`post_tool`/`on_large_output`/`on_context`），把现有 4 类横切逻辑（审计/裁剪/脱敏/pitfall 记录）从节点里解耦出来 |
| s05 todo_write | TodoWrite 工具让模型**自己维护计划**，防跑偏 | Planner 产出 `PlanStep`，但**计划不可被模型中途改写**；无 todo 状态工具 | ⚠️ | 可借鉴：给 executor 一个 `todo_write`，让 analyst 多维度分析时**自管理清单**（当前靠 `iteration.py` 防 drift，但模型无自主计划工具） |
| s06 subagent | 子任务**独立上下文**（独立 messages + 独立 tools），跑完只回摘要 | `review.py` 盲评子 agent 已有独立上下文；`experts.py` 专家名册是**同一上下文换 persona** | ⚠️ | **中价值**：把专家名册升级成真子 agent（独立 messages + 独立工具子集 + 只回结论），避免专家对话污染主上下文 |
| s07 skill_loading | Skill 用到**再加载**（渐进披露，省 token） | `tool_drawer.py` 已做工具渐进披露；skill/knowledge 文件库是**全量注入** | ⚠️ | 可借鉴：文件库 skill 按 query 相关性**按需加载**，而非全塞 context（当前 `context_budget.py` 只是被动裁剪，不是主动按需选） |
| s08 context_compact | 上下文满时**先整理再 LLM 总结**成 compact 摘要，断点续跑 | `context_budget.py` + `handoff.py` 已做**被动裁剪** + handoff note | ⚠️ | **中价值**：缺"LLM 主动总结压缩"这一档（当前只裁不总结）。长任务时把旧 tool_results 用 LLM 压成结构化摘要而非硬截断 |
| s09 memory | 重要信息**跨会话**保留（文件式 memory） | `pitfall.py`（教训库）+ `clarify_memory.py`（澄清记忆）+ long_term tenant | ✅ | 已有。s09 的 `MEMORY.md` 索引心智可借鉴到 pitfall 检索（当前是全量还是检索未确认） |
| s10 task_system | 任务状态机：`pending/blocked/in_progress/done` + 依赖 + 可协调 | 有 `supervisor.py`（子 agent 协调）+ 异步 job，但**无带依赖的任务状态机** | ⚠️ | 低优先（本项目是单分析流水线，非多任务编排）。除非做"多报表批量生成" |
| s11 background_tasks | 慢操作**放后台**，主循环不阻塞 | `jobs/async_analysis.py` + arq 已有异步长任务 | ✅ | 已有。可借鉴 s11 的"后台任务在主循环里 `poll` 并把结果回灌"心智 |
| s12 cron_scheduler | 按时间**启动**任务 | 未见 cron 调度 | ❌ | 低优先（数据分析 agent 暂无定时需求）。若做"每日自动巡检报表"再上 |
| s13 agent_teams | 多 agent **团队协作协议**（MessageBus + 角色分工） | `supervisor.py` 已有多 agent 协调（653 行） | ⚠️ | 已有雏形。s13 的 **MessageBus（inbox/outbox 文件协议）**比直接函数调用更解耦，可选升级 |
| s14 mcp_plugin | 发现并调用**外部 MCP 工具** | MCP client/server 已完整（`integrations/mcp_client`） | ✅ | 已有，且比教学版完整（有 registry + store + API） |
| s15 integrated_harness | 上述机制**统一进一个循环** | 能力分散在 30+ 文件，**无统一装配层** | ⚠️ | 这是"集成度"问题非"能力缺失"。`graph.py` 已是事实装配层，可借鉴 s15 的"一个循环串起 tools+permission+hooks+compact"收敛心智 |
| s16 workflow_runtime | **模型决定单步，脚本决定编排**（run_id + lock + schema 填充） | Planner 出计划、executor 执行已是此模式 | ✅ | 已有等价物（`PlanStep` + `run_executor_all`） |
| s17 goal_loop | 模型提停止，**独立判官**决定是否真停（防早停/防无限跑） | `rigor.py` + `fail_guard.py` 有反早停；`iteration.py` 有 drift 检测 | ⚠️ | 可借鉴 s17 的 **`StopDecision` 独立判官对象**：把"reflection 决定停"和"独立 goal 评估器复核是否该停"拆成两个角色，当前混在 reflection 一个节点里 |

**计数**：✅ 6 ｜ ⚠️ 9 ｜ ❌ 2（hooks、cron）

---

## 二、和"质量护栏"的优势区（本项目反超教学 harness 的地方）

教学 harness（learn-claude-code）**没有**、而本项目**已落地且更严谨**的领域护栏：

1. **数值溯源/grounding**：`grounding.py` 三层匹配（直接/单位换算/同步骤减法）+ constituent
   粒度 + 双层口径（traced/grounded）。教学 harness 的工具结果直接进上下文，**不验数字来源**。
2. **验收门禁**：`acceptance_gate.py` + Reflection 联动 + 按误报率收紧 BLOCK。教学 harness 无此概念。
3. **SQL 安全**：`sql_ast_guard.py` + `sql_precheck.py`（只读守卫）。教学 harness 的 `run_bash` 只有 deny_list。
4. **口径注册表**：`caliber.py`/`caliber_registry.py` 统一业务口径。教学 harness 无领域语义层。
5. **HITL fail-closed**：`hitl.py` token 不可推导 + 全审计。s03 是简单 `input()` 确认。

> **战略判断**：不要为了"像 Claude Code"把这些领域护栏拆掉去套通用 harness。
> 正确方向是**把通用 harness 的骨架能力（hooks/工具注册/压缩/子上下文/goal loop）
> 移植进来，让领域护栏挂在这套骨架上**——两者互补，不是替代。

---

## 三、落地路线（按 ROI 排序，建议一次一个）

### P0 · 通用工具注册表（s02）——最高 ROI
**差距**：9 个工具散在 4-5 处，加工具要改多处。
**做法**：抽 `app/core/agents/data_analyst/tool_registry.py`，声明式
`@register(name, schema, permission)` 装饰器，`complete_with_tools` 从 registry 读工具集。
**开关**：`tool_registry_enabled`（默认关，灰度）。
**量**：0.5-1d。**收益**：加工具从改 5 处变 1 处，且 `complete_with_tools` 协议层工具调用可复用同一 schema。

### P0 · Hook 系统（s04）——扩展性根基
**差距**：审计/大输出裁剪/脱敏/pitfall 记录硬编码在各节点。
**做法**：`app/core/agents/data_analyst/hooks.py`，`register_hook("pre_tool"|"post_tool"|"on_large_output", cb)` +
`trigger_hooks(event, block)`。把现有 4 类横切逻辑迁到 hook。
**开关**：`hooks_enabled`（默认关）。
**量**：1d。**收益**：新增横切能力（如新的脱敏策略、新的审计维度）不再改节点，挂 hook 即可。这是后续所有能力扩展的地基。

### P1 · LLM 主动上下文压缩（s08）——长任务必需
**差距**：`context_budget.py` 只被动裁剪，不 LLM 总结。
**做法**：在裁剪前，把超阈值的旧 `tool_results` 用 light-tier LLM 压成结构化 compact 摘要（保留数值+结论，丢中间过程）。
**开关**：`context_compact_enabled`（默认关，复用 handoff 基建）。
**量**：1d。**收益**：长任务/多维度分析不再因硬截断丢关键数字，直接提升长 case 完成率。

### P1 · 独立 Goal 判官（s17）——反早停升级
**差距**：reflection 既当"执行者"又当"停不停"的裁判。
**做法**：拆出 `goal_judge`——reflection 提议停止后，独立用一次 light-tier LLM 复核
"用户 query 是否真被证据充分回答"，返回 `StopDecision{continue, reason}`。
**开关**：`goal_loop_enabled`（默认关）。
**量**：0.5-1d。**收益**：降低"证据不足却 PASS"的早停率（这是 s17 的核心价值，且和现有 rigor 互补）。

### P2 · 真·子 agent 独立上下文（s06）——专家名册升级
**差距**：专家名册是同上下文换 persona，污染主上下文。
**做法**：专家子 agent 用独立 messages + 独立工具子集，只回 `{verdict, findings, confidence}`。
**开关**：复用 `review_enabled` 或新增 `expert_subagent_enabled`。
**量**：1-1.5d。**收益**：主上下文不被专家长对话撑爆，专家可并行。

### P3 · 暂缓（按需）
- **s05 todo_write**：多维度分析时给模型自主清单工具（等真实 case 证明 planner 计划不够用）。
- **s10 task_system / s12 cron**：除非做批量报表/定时巡检。
- **s13 MessageBus**：supervisor 已够用，除非多 agent 通信变复杂。

---

## 四、不采纳 / 需警惕

- **不抄 `claude-code-best` 反编译代码**：JS↔Python 跨栈 + 反编译质量存疑 + 法律风险，只当架构参考书。
- **不接 `free-claude-code` 网关**：它是 LLM 额度代理，与 agent 能力无关，且接第三方额度通道有合规/稳定性风险。
- **不为了"像 Claude Code"拆掉领域护栏**：grounding/验收门禁/sql 守卫是本项目核心竞争力，通用 harness 是给它当地基，不是替代。
- **不引入 s01 单循环替换六节点流水线**：领域流水线是合理特化，强行通用化会丢掉 reflection/replan 语义。

---

## 五、落地约束（与既有规范一致）

1. **每个能力一个开关，默认关**，灰度推进，不破坏既有 2000+ 测试与本地开发行为。
2. **fail-open 优先**，安全类（permission 已是 fail-closed）除外——与 `hitl.py` 同源纪律。
3. **先补测试钉契约再改实现**，尤其 P0 工具注册表（改的是工具装配路径，回归面大）。
4. **通用 harness 是地基，领域护栏挂其上**，不做替代式重构。

---

## 六、落地状态与 API 暴露面（HARNESS/01）

五项能力已落地为独立模块，各带开关（默认关）：`harness_hooks_enabled`、
`tool_registry_extensions_enabled`、`context_active_compression_enabled`、
`goal_judge_enabled` + `goal_judge_max_extra_replans`、`subagent_delegation_enabled` +
`subagent_max_chars`。模块位置：`app/core/harness/{hooks,tool_registry}.py`、
`app/core/memory/active_compression.py`、`app/core/agents/data_analyst/{goal_judge,subagent}.py`。

通过 `app/api/routes/harness.py` 暴露成可触发端点（前端 / eval 可直接驱动）：

| 端点 | 方法 | 能力 | 说明 |
|---|---|---|---|
| `/harness/tools` | GET | s02 工具注册表 | spec 名单 + 可规划性 + 实现绑定态 |
| `/harness/hooks` | GET | s04 hooks | 各事件已注册回调数（不暴露回调实现） |
| `/harness/goal-judge` | POST | s17 goal 判官 | 给目标 + findings，返回结构化 verdict |
| `/harness/subagents/run` | POST | s06 子 agent | 单个独立上下文委托 |
| `/harness/subagents/delegate` | POST | s06 子 agent | 批量委托（≤8），单条失败不打断其余 |

如实暴露纪律：goal_judge / subagent 在开关关闭或 mock 模式下返回
`{"ok": False, "error": ..., "switch": "<开关名>"}`——这是"没接"而非"查过没结果"。
context compression（s08）不暴露执行端点：它是 graph 内 reflection 后自动触发的内部动作，
强行暴露会造成"看似可单独跑、实则无 state 上下文"的误导；可见性走 run
`metadata["context_compression"]`。

## 七、AGENTLOOP/01 · 模型驱动单循环执行器（s01）

s01 的 insight 是让模型自己拿方向盘：单循环 `while: LLM 决定调哪个工具 → 执行 → 观察 →
喂回`，模型每步自主决定"下一步调什么 / 传什么参数 / 何时结束"。本项目原是六节点固定
流水线（节点内局部 LLM 决策，节点间路径写死）。AGENTLOOP/01 新增一个**可选执行器**
`run_agent_loop`，把 s01 的单循环心智接进来，而**不掀掉**六节点流水线。

**开关**：`agent_loop_enabled`（默认关）+ `agent_loop_max_iterations`（默认 24）。
模块：`app/core/agents/data_analyst/agent_loop.py`。

**接入点**：`graph.py` 的 `_drive_sync` 与 `_stream_analysis_inner`（同步/流式一致），
均在 `run_context` + `_resolve_route` 之后、`_try_iteration` 之前。`run_agent_loop`
返回非 None → 走 `_finish_agent_loop` 收尾；返回 None（关闭/mock/无
`complete_with_tools`/异常）→ **回落现有固定流水线，零影响**。

**设计决策（三条纪律）**：
1. **模型自由，护栏不动**：自由度在"调度"。工具调用一律走 `execute_tool`，rate limit /
   RBAC / PreToolUse hook / 重试 / 审计 / 上下文裁剪全部生效。模型不能靠换执行器越权。
2. **不覆盖模型报告**：`_finish_agent_loop` 刻意不走 `run_reporter`（那会用 LLM 重生成、
   抹掉模型在 `submit_report` 写的定稿，违背"模型自主交付"语义）。只补四件非破坏性护栏：
   ① `append_citations` 数字来源 ② 图表内嵌（collect/auto/embed）③ `run_lint` 数字 lint
   ④ `trace_coverage` 溯源埋点。全部 fail-open。
3. **默认关，灰度**：`submit_report` 是循环结束信号工具（不进 `TOOL_SPECS`、不执行计算）；
   每轮只执行第一个 tool_call（一步一决策）；迭代耗尽产出 best-effort FAILED，不卡死。

**与流水线关系**：不是替代，是**并存的可选执行器**。领域流水线的价值在 reflection /
replan / 口径等"代码编排保证的语义"；agent loop 的价值在"模型自主决定调度路径"。
sql_only / quick_answer 轻模式不抢（仍走既有轻终端）。这对应文档第四节"不引入 s01
单循环替换六节点流水线"的判断——现在是"默认关的单循环"而非"替换"。

**已知边界（诚实标注）**：agent loop 不产结构化 `analysis.findings`，所以
`append_citations` / acceptance_gate 的 findings 级溯源对它的报告**不生效**（findings
为空）。数字正确性靠 `run_lint`（`report_lint_enabled` 开时）兜底。这是"模型自主交付"
与"结构化溯源"的取舍：开启 agent loop 换取调度自由度，暂让出 findings 级门禁。后续若要
补齐，可让模型在 `submit_report` 里同时产出 findings 结构，或收尾时从报告回抽 findings。
