# EDAA 优化设计包（基于 GitHub 同类项目调研）

> 编制日期：2026-11-19
> 调研对象：GitHub 上同类 Agent Skills / 多 Agent 设计 / 评测框架 / 企业级 Text-to-SQL 实践
> 目标：为 Enterprise Data Analyst Agent（下称 EDAA）给出**有依据、可执行**的优化方向，并作为 Codex / Claude Code 子 agent 的任务输入。

---

## 一、调研来源与核心结论

### 1.1 Agent Skills 与多 Agent 设计

| 来源 | 可借鉴点 |
|---|---|
| `muratcankoylan/Agent-Skills-for-Context-Engineering`（multi-agent-patterns） | **核心洞察：子 agent 的存在理由是「隔离上下文」，不是「角色扮演」**。三种主流形态：supervisor/orchestrator（集中控制）、peer-to-peer/swarm（灵活交接）、hierarchical（分层抽象）。失效模式：① Supervisor 瓶颈——它累积所有 worker 的上下文导致饱和；② 协调开销吃掉收益；③ 共识谄媚（sycophancy）；④ 错误沿链传播。**缓解：强制 worker 返回蒸馏摘要（output schema 约束）+ checkpoint 持久化 supervisor 状态而不携带全量历史。** |
| `geniusjia666/agent-system-design-cn` | 7 步设计流程 + **交接契约 7 要素**：identity / objective / scope / constraints / context / output_format / stop_condition。**4 档选型：提示词 → 工作流 → 单 Agent → 多 Agent；能用简单档位就不上复杂档位**，多 Agent 必须有上下文/工具/权限上的隔离理由。 |
| `X33834/awesome-skillkit` | 18 个 Expert Teams / 219 个专家 agent，纯 Markdown 编排协议；每条链是「lead + 专家 + 只读 QA」并带**阶段门禁**与交接契约。 |
| `seb1n/awesome-ai-agent-skills` | 103 个开箱 Skill；**渐进式披露**（启动只读 name+description，命中才加载正文，执行中按需读 scripts/references/assets）；CI 校验 name/描述/链接/数量/语法。 |
| `libukai/awesome-agent-skills` | 开放规范：SKILL.md 正文 < 500 行 / 5000 tokens，细节拆到 references/；`name` ≤ 64 字符且须与目录同名。 |

### 1.2 评测与质量门禁

| 来源 | 可借鉴点 |
|---|---|
| `hoomanesteki/tracegym-ai-agent-evaluation` | **Record → replay → score → gate**，OTel 原生。L1 确定性检查（schema/引用溯源/SQL AST 守卫/执行准确率/工具选择/轨迹/PII/成本时延预算）+ L2 跨家族 LLM-judge 集成（意见不合返回 `NEEDS_REVIEW` 而非硬判）。**Gate 只在高置信信号上阻断合并**：新增不变量失败、均值下降且 95% CI 不跨零、成本回归；软信号只 WARN 不阻断。统计严谨性：配对 bootstrap、符号检验、Cohen's κ（附原始一致率与 PABAK）、校准阶梯（校准不足就把 judge 降级为 advisory 而不是假装有数）。 |
| `felmonon/agent-reliability-harness` | **零依赖、policy-as-code**：用声明式策略校验**录制好的**轨迹（工具契约、轨迹规则、预算、溯源、序列、副作用），产出稳定规则 ID 的确定性发现，与 baseline 对比只让 CI 在**真实回归**上失败。已测：34 个种子用例 34/34 正确检出，precision=recall=1.0，字节级可复现，0.03ms/轨迹。 |
| `peshotan/agent-eval-harness` | 关注普通单测答不了的问题：模型是否按结构作答、agent 是否选对工具与参数、轨迹是否高效/有据/无环路、改动是否「质量提升而时延成本可接受」。CI 门禁**不需要付费模型凭据**。 |
| `harness/harness-evals` | 五维度：正确性 / 有据性 / 安全 / 轨迹 / 性能；每指标归一化 0–1 + 可配置阈值。 |

### 1.3 企业级 Text-to-SQL 与语义层

| 来源 | 核心做法 |
|---|---|
| **GitHub 官方 Qubot 复盘** | **语义层才是企业 Agent 的灵魂，不是 LLM 本身**。每个指标唯一名 + 审核过的 SQL 模板；维度字典含允许取值；同义词映射（DAU/日活/daily active → 同一指标）；关系图谱（哪些表能 join、用哪个键）。**顺序从「先生成后校验」改成「先约束后生成」**：映射不上就**反问澄清**而不是瞎猜——宁可覆盖度低，也要每个回答都站得住。评估四层：人工标注黄金集 / 按难度分类评估 / 离线+在线隐式信号（重问、点踩）/ 失败案例归档进 backlog。**可解释性在企业场景比响应速度重要 10 倍**：展示「把你的问题理解成哪个指标/哪些维度 / 用的哪个 SQL 模板 / 实际 SQL / 数据来自哪张表、最后更新时间」，每步可质疑、可一键改正，且**澄清会被记住**。 |
| `book.zyh.lol` E07 | 不要整库 schema 丢给模型 → **按业务场景暴露 schema 白名单**（表/允许列/必需过滤条件/只读）。链路：**NL → 查询计划 → SQL**（不一步到 SQL）。**SQL AST 校验**（语句类型只允许 SELECT / 表名白名单 / 字段白名单 / 必含用户或租户过滤 / 必须有 limit / 只允许预定义 join），不靠字符串匹配。权限**双保险**：工具层注入 user_id/tenant + 数据库 RLS。结果控量：默认 limit、聚合优先、明细需更明确意图。 |
| `kannguyen1/agent-research-book` §138 | 生产级 Text-to-SQL 六类结构性失败：schema 幻觉 / 错误 join / 破坏性操作 / 隐私泄漏 / 失控查询 / **静默语义错误（查询跑通但答案错，用户还信）**。对策：schema 感知检索（500+ 表）、语义检索、受限生成、**执行前校验 + 查询修复循环（有迭代上限）**、安全包装。 |
| `datahub` Analytics Agent | 不自建语义模型，而是**读组织已有的元数据**（术语表、血缘、质量信号、真实查询行为），生成前丰富上下文、发现缺口写回。 |

---

## 二、EDAA 现状与差距对照

### 2.1 已经做得好的（不要重复造）

- 六阶段状态机 + Reflection 门禁（确定性 `gate.py` + `rigor.py` + LLM 判定），`MAX_REPLANS=2` 且连续同计划判无进展
- 工具层安全：SQL 只读正则 + `data_guard` 表/列/行三级 + Python AST 沙箱 + 密钥脱敏
- 溯源链路 `claim → sql_id → SQL → 行样本`（E1）
- 三级 token 预算、prompt 注入防护、上下文压缩、审计、HITL、DLP
- CI 已有 6 个 job（含 live 真库、镜像体积门）
- **前端单测当前 27 套件 / 172 用例全绿**（README 里「44 passed / 15 failed」的漂移描述已过期）

### 2.2 差距（按调研结论逐条对照）

| # | 差距 | 依据 | 影响 |
|---|---|---|---|
| **G1** | **语义层只是「注册表」，不是「生成前约束」** | Qubot：先约束后生成 | 这是 EDAA 最大的短板。当前 Planner 直接让模型写 SQL，模型不知道口径，产出「语法对、口径错」的静默语义错误（1.3 六类失败之六） |
| **G2** | **SQL 校验是字符串/正则，不是 AST** | E07 / §138：AST 校验才不可绕过 | 正则可被注释、大小写、嵌套结构绕过；无 join 白名单，错误 join 返回垃圾 |
| **G3** | **无数据库侧 RLS** | E07：权限必须下沉到数据库 | 权限只靠应用层，工具层漏过滤就越权 |
| **G4** | **评测无回归门禁语义** | TraceGym / ARH | 当前 eval 跑一次出报告，**没有 baseline 对比**、没有「只在真实回归上阻断」的门禁语义；改 prompt 无法知道是变好还是变坏 |
| **G5** | **无离线可复现的评测** | TraceGym frozen replay（$0、字节级可复现） | 每次评测都要真模型真钱；无法在 CI 里零成本回归 |
| **G6** | **澄清不会被结构化记住** | Qubot：澄清后记住，下次不再问 | 当前 CLARIFY 是回合终止态，答完续跑，但口径澄清不沉淀 |
| **G7** | **MCP 外部工具未接入调用链** | 项目自身已知局限 | `mcp_servers` 只做配置与连通性，外部工具进不了 Agent |
| **G8** | **无多 Agent 交接契约** | agent-system-design 7 要素 | `supervisor.py` 有并行子任务，但派发是内部 dict，无标准化交接/门禁/摘要约束 |
| **G9** | **文档与实现漂移** | 本次实测：README 前端测试数字已过期 | 信任成本 |
| **G10** | **无 Skill 渐进式披露** | Skills 开放规范 | 当前技能是全量注入本轮提示词（`skill_max_chars` 截断），无 name/description 发现层 |

---

## 三、优化方向（按优先级）

### P0-1 语义层升级为「生成前约束」（对应 G1，最高价值）

**目标**：把「指标/维度/同义词/SQL 模板/关系图谱」从「可查的注册表」变成「Planner 生成前必须先映射、映射不上就反问」的硬约束。

**做法**（在现有 `caliber_registry.py` + `core/tools/schema_tool.py` 上扩，不重写）：
1. 扩 `caliber_registry`：每个指标增加 `sql_template`（参数化）+ `allowed_dimensions` + `synonyms` + `join_keys`。
2. 新增 `semantic_resolver` 阶段（在 Context 与 Planner 之间）：把自然语言映射到指标/维度；命中 → 把 `sql_template` 注入 Planner 的约束；未命中 → 走 CLARIFY 反问。
3. Planner 增加约束：**有模板的指标必须用模板**（参数填充），不允许自由写该指标的 SQL；无模板的才走 `freeform`。
4. 报告端展示「你的问题被理解为指标 X / 维度 Y」（Qubot 的可解释性），每步可质疑。

**验收**：新增 golden 用例——「活跃用户数」类歧义问题必须命中澄清；有模板指标产出的 SQL 必须与模板参数化后一致（AST 等价）。

### P0-2 SQL 校验升级为 AST 校验（对应 G2）

**目标**：执行前用 AST 解析校验，替代/补强现有正则。

**做法**：
1. 引入 SQL 解析（按方言：sqlite → `sqlglot`（纯 Python、支持多方言、无重依赖））。
2. 校验项：语句类型仅 SELECT；表名 ∈ 白名单；列名 ∈ 白名单；**必须含用户/租户过滤条件**；必须有 LIMIT；**join 只允许预定义 join 对**。
3. 校验失败 → 把**真实表/列清单 + 方言要点**回灌 error（现有 `sql_precheck.py` 已有雏形，扩成 AST 版）。
4. 保留现有正则作为第一层快速拦截。

**验收**：新增对抗用例——构造能绕过正则的 SQL（注释夹心、大小写、嵌套），必须被 AST 层拦下；正确 SQL 不被误杀（回归现有 `sql_precheck` 22 个用例全绿）。

### P1-1 评测回归门禁（对应 G4 / G5）

**目标**：评测不再是「跑一次出报告」，而是「baseline 对比 + 只在真实回归上阻断」。

**做法**：
1. 给 `app/eval/runner.py` 加 `baseline` 保存/对比：产出 `baseline.json`（每用例分数 + 关键指标 + 成本 + 时延）。
2. 门禁语义分级：**BLOCK**（新增不变量失败 / 均值显著下降 / 成本超硬限）；**WARN**（软信号，只标注不阻断）。
3. 零成本离线层：把已有的 Mock/离线用例 + 录制响应做成 **frozen replay**，CI 无 key 可跑，字节级可复现。
4. 统计：配对 bootstrap 报 95% CI；不足样本只 WARN 不 BLOCK（避免现有「分母 1 条就判红」的读数陷阱——`pending-real.md` 已多次被这个坑到）。

**验收**：CI 新增 eval-gate job；播种 10 个回归（丢引用/跳过脱敏/破坏性 SQL/丢 GROUP BY…）必须 10/10 被抓。

### P1-2 交接契约标准化（对应 G8 / 多 Agent 模式）

**目标**：`supervisor.py` 的子任务派发改用标准交接契约（7 要素），worker 返回**蒸馏摘要**而非全量上下文（防 Supervisor 瓶颈）。

**验收**：契约字段齐备；worker 输出强制 schema；子任务上下文隔离（互不污染）。

**已落地（2026-11-20）**：

- **交接契约 7 要素**：`SubTask` 新增 `identity / scope / constraints / context / output_format / stop_condition`（`objective` 原有），全部带默认值保持向后兼容；新增 `to_contract()`（dict 序列化）与 `contract_text()`（可读文本渲染）。
- **契约必填**：`plan_subtasks()` 生成子任务（含单任务回退路径 `_make_single_subtask`）时从父 `AgentState` 派生 `context`（父目标 / 时间范围 / 口径 / 分析对象）与默认约束（只读、不得跨源 join、独立执行），并填 identity / scope / output_format / stop_condition，不留空。
- **蒸馏摘要防瓶颈**：新增 `SubTaskSummary`（`sub_id / title / status / objective / key_findings / metrics / limitations / evidence_count / confidence`）与确定性 `summarize_subtask()`（无额外 LLM；从 `analysis.findings / analysis.metrics / analysis.limitations / analysis.reflection.confidence / tool evidence` 抽取）。`_merge_reports()` 的 master_report 只放蒸馏摘要（标题 + 关键发现 + 指标 + 局限 + 置信度/证据数），全量报告与契约存入 `metadata["supervisor"]["full_reports"]`。
- **错误隔离**：失败子任务以错误占位呈现，其它子任务摘要正常合并，主报告状态仍为 FINISH。
- **单任务路径不变**：`run_supervisor` 对单子任务直接返回 `parent_state`，不走蒸馏/merge。

**真跑证据**（2026-11-20，`venv/Scripts/python.exe -m pytest -q tests/test_supervisor_contract.py tests/test_supervisor.py`）：

```
.................                                                        [100%]
17 passed in 1.52s
```


### P1-3 MCP 外部工具接入调用链（对应 G7）

**目标**：已配置的外部 MCP server 工具进入 REGISTRY 可被 Agent 调用。

**注意**：**只做只读工具**；接入后必须走现有 `execute_tool` 的鉴权/限流/审计，不重写安全。

**已落地（2026-11-20）**：

- **注册层**：新增 `app/core/integrations/mcp_client/registry.py`。`load_enabled_servers()` 读启用配置；`build_mcp_tools()` 逐个 `probe()` 发现工具；`register_mcp_tools()` 写入 `REGISTRY` 并返回 `{server_id: [工具名]}`。
- **命名空间**：一律 `mcp__<server_id>__<tool>`。与内置同名（如外部也叫 `sql_query`）不会覆盖——内置键仍在，外部是另一个键；工具名自带 `__` 的会被拒绝（防解析歧义）。
- **只读硬门槛**：server 配置 `read_only: true` 才注册；**缺省是 false**（历史 JSON / 手写配置漏字段不会被误放大）。工具级 `read_only: false` 再收紧一层；非只读 server 跳过并 warning，返回 `skipped.reason=not_read_only`。
- **调用链**：`execute_tool` 先查内置，未命中且是 `mcp__` 命名空间才懒加载外部工具。**安全链路完全复用**：RBAC（`READ_DATA`）→ 限流（30/min）→ `_cap_output`（2000 行 / 20000 字符）→ `apply_masking` → `drop_denied_columns` → `_audit`。
- **输入只留摘要**：`ToolResult.input` 为 `{tool, args}`，字符串 >200 字符、列表/字典只留计数与预览；不落外部原始大 payload。
- **输出脱敏**：外部返回规整成顶层 `rows`（嵌套容器转字符串、单元格 2000 字符封顶），原始 `text`/`structured` **不透传**——否则会绕过 `mask_rows` 成为 PII 盲区。
- **失败即结果**：`probe` 超时/抛错、调用超时、非 dict 返回都转结构化 `ToolResult(status="FAILED")`，外部工具错误类为 `RETRYABLE`；**永不抛异常**。
- **冷启动**：probe 结果按 `server_id + 配置指纹` 进程级缓存（成功 5 分钟 / 失败 60 秒）；`run_context` 只起 daemon 线程预热，主流水线不等；首次调用仍可懒加载。
- **可见性**：`run_planner` 把外部工具（小集合全给，大集合才按语义路由，`mcp_tool_top_k` 默认 4）注入 `available_tools` / `external_tools`，并写 `metadata["mcp_tools"]`；`build_executor_params` 对 `mcp__` 工具直接透传计划 `input`。
- **溯源**：每次外部调用写 `state.metadata["mcp_calls"]`（tool/server/step/status/耗时，最多 50 条），内置工具行为不变。
- **REST**：`MCPServerCreate/Update` 增加 `read_only`；新增 `GET /api/v1/mcp/servers/agent/tools`，返回 Agent 实际可用的外部工具与未注册原因。

**如何配一个只读 MCP server**（`data/mcp_servers.json`）：

```json
{
  "servers": [
    {
      "id": "time",
      "name": "time",
      "transport": "stdio",
      "command": "cmd",
      "args": ["/c", "npx", "-y", "@modelcontextprotocol/server-time"],
      "env": {},
      "enabled": true,
      "read_only": true
    }
  ]
}
```

保存后重启（或等首次调用懒加载）即可在 planner 看到 `mcp__time__get_current_time` 之类的工具。**不要**给写操作 server 标 `read_only`：它会被跳过，这是设计而非缺陷。

**真跑证据**（2026-11-20，`venv/Scripts/python.exe -m pytest -q`）：

```text
tests/test_mcp_tool_bridge.py .................. 17 passed
tests/test_mcp_servers_api.py + store + 审计/脱敏/权限/路由/守卫回归 → 139 passed in 53.92s
```

**未完成 / 边界**：

- 本机 `venv` **未安装 `mcp` 包**，故本卡全部用 fake transport（注入 `client.probe` / `client.call_tool`）真跑；真实 stdio/SSE/HTTP 端到端未在本机验证。`tests/test_mcp_server.py`（服务端暴露方向）因同一原因 12 条基线失败，与本次改动无关（报错发生在未改的 `mcp_server.py` 导入处）。
- 只读判定依赖配置显式声明，不做工具级语义推断（无法从 schema 可靠判断写操作）。

### P2 文档与信任修复（对应 G9 / G6）

**✅ 已落地（2026-11-20）**

- **README**：
  - 「44 passed / 15 failed」→ 实测 **27 套件 / 172 用例全绿**，并保留「`<label>` 渲染成 `<div>` 属 a11y 缺口」这条判断。
  - 「MCP 只做到配置+连通性」→ 改为「已接入调用链，只读边界是**显式声明**（`read_only: true`）而非自动判定」。
  - 删掉无日期的 `1654 passed` 绝对数字，换成**口径说明 + 跨测试污染警示**（实测本机全量并发跑会出现 78 条假失败）。
- **`docs/progress/pending-real.md`**：顶部加**权威状态块**，显式声明：
  1. 正文是历史流水账，不是当前状态；
  2. 「402 / 余额不足 / FINISH 率 0.867」等未标日期的数字**一律视为历史**；
  3. 当前实测状态表（含「真实模型质量基线仍未取得」这一条诚实缺口）。
- **CHANGELOG**：新增 D70 条目，逐条留档 + 实测数字。

**🟡 未完成**

- **口径澄清沉淀**（CLARIFY 问答对写入长期记忆/口径注册表，下次同指标不再问）
  —— **未做**。当前 CLARIFY 答完只续跑本轮，不沉淀。
  这项的价值需要真实业务指标字典才有意义（现在注册表只有 4 条合成指标），
  故本轮判断为**低优先、暂缓**，如实记于此处而非假装完成。


---

## 四、派给 Codex / Claude Code 的分工（草案）

| 线 | 内容 | 理由 |
|---|---|---|
| **Codex 线** | P0-2 SQL AST 校验（`sqlglot` 引入 + AST 校验层 + 对抗用例）→ 独立模块，边界清晰，适合单 agent 深做 | 依赖最少，可先落地 |
| **Claude Code 线** | P1-1 评测回归门禁（baseline 语义 + 分级门禁 + 种子回归） | 与 SQL 校验无文件冲突 |
| **串行后续** | P0-1 语义层（依赖 P0-2 的 AST 能力做模板等价校验） | 价值最高但依赖前置 |
| **收尾** | 我（Hermes）跑全量测试 + 真环境验证 + 汇总报告 | — |

**并行纪律**：两条线各开独立 git worktree / 分支，禁止同时改同一文件；每条线交付前必须自己跑通相关测试套件。

---

## 五、本次派工前置发现（诚实记录）

1. **前端单测已全绿**：`cd web && npx vitest run` → `Test Files 27 passed (27)` / `Tests 172 passed (172)`。README「十五、已知局限」里「44 passed / 15 failed」的表述**已不成立**，属文档漂移。
2. **后端 pytest 全量跑耗时较长**（本地已跑 >7 分钟未完），CI 有增量 block 门，派工时要求子 agent **分模块并行**而不是全量单跑。
3. 项目最后提交 2026-10-25，当前工作区干净、在 `main`、无远端新提交。
