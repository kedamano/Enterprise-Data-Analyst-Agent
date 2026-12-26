# HARNESS/02 — 数据分析 Agent 的运行时升级

日期：2026-12-26

## 目标

参考 Claude Code / Alma 等开源 harness 的运行时设计，把模型驱动的单循环从
"能调工具的 while 循环"升级为面向企业数据分析的完整 harness：

- 模型看到的是完整分析师方法论，而不是一段极简指令；
- 独立工具调用可并行，编排/控制工具保持顺序；
- 长任务上下文有界、可回读，不静默丢证据；
- 长分析有可见任务清单，技能按需加载；
- 交付前有独立目标判官，结构化发现可进入溯源与验收门禁。

## 模块

| 文件 | 职责 |
|---|---|
| `app/core/harness/loop_runtime.py` | system prompt 组装、工具历史压缩/归档、todo、技能目录/加载、子 agent 委托、循环控制工具 schema |
| `app/core/prompts/data_analyst/loop.md` | 单循环操作规则（证据优先、并行、收敛、技能、交付契约） |
| `app/core/agents/data_analyst/agent_loop.py` | 并行工具批次、控制工具分派、Goal Judge 门禁、结构化交付 |
| `app/core/tools/archive_tool.py` | 按内容哈希回读归档 payload |
| `web/src/components/TodoProgress.tsx` | 控制台实时任务清单 |
| `web/src/components/Logo.tsx` | 修复缺失的品牌组件（构建阻塞） |

## 关键行为

1. **Prompt**：`system.md` + `loop.md` + `SECURITY_CLAUSE`，再按需附加本轮上下文、
   技能目录、已选技能、任务清单、长期记忆。所有动态块 fail-open。
2. **并行**：同一轮多个数据工具用 `ThreadPoolExecutor` 并发；每个任务复制
   `contextvars`，保留 RBAC principal / trace 上下文；结果按模型顺序写入
   `state.tool_results`，`on_step` 每个工具触发一次。
3. **上下文压缩**：最近 N 条保留 8 行样本，旧条目保留 2 行摘要；超过 2000 字的
   payload 归档并给出 `archive_key`；超预算时从最旧条目开始丢样本/输入/整条，
   并在 prompt 与 metadata 中披露。
4. **Todo**：`update_todo` 维护 `pending / in_progress / completed`；`make_plan`
   后自动从计划播种；SSE 下发 `todos`，前端 `TodoProgress` 展示。
5. **技能**：system prompt 只列启用技能目录；`load_skill` 读取正文并注入下一轮
   `loaded_skills`，避免全量技能撑爆上下文。
6. **委托**：`delegate_task` 暴露隔离上下文的子 agent；结果写入
   `agent_loop_subagent_results` 并注入下一轮。
7. **Goal Judge**：开启 `GOAL_JUDGE_ENABLED` 后，`submit_report` 前由独立判官复核；
   未达成且额度未用尽时拦截交付，注入缺口与 `next_objectives`。
8. **结构化交付**：`submit_report` 可选 `key_findings` / `limitations` /
   `confidence`，回填 `state.analysis`。

## 验证

```bash
.venv/Scripts/python.exe -m pytest tests/test_agent_loop_harness.py \
  tests/test_agent_loop.py tests/test_agent_loop_mock.py \
  tests/test_harness_capabilities.py tests/test_how_agentic_integration.py -q
# 72 passed, 1 skipped

cd web && npm run build
# tsc -b && vite build 通过

cd web && npm run test -- --run src/components/TodoProgress.test.tsx
# 3 passed
```

离线端到端 smoke（MockLLM）：
`run_analysis("demo_harness_1", "上季度各区域营收趋势如何")` → `FINISH`，
5 次工具调用，`agent_loop.ended=submit_report`，任务清单自动播种。

## 已知基线问题（非本次引入）

- 前端 `AuthCentre.test.tsx` / `AuthCentre.oidc.test.tsx` 仍按旧的双滑块 overlay
  设计断言，与当前分屏 tab 组件不一致（18 个失败）。
- 后端全量离线套件存在若干历史/环境相关失败（可选 embedding 依赖、OpenAI 3.x
  空 key 构造、旧测试桩缺字段等），详见全量运行输出。
