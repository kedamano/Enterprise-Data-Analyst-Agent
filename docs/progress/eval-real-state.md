# 真实 LLM 全场景评测收敛 - 当前状态

> 更新时间：2026-12-27 07:45 Asia/Shanghai

## 结论

- dsh 端点 `http://127.0.0.1:8326/v1` 可用；本轮对 `q_region_top` 做了 3 组真实 LLM 评测。
- **1024 token 预算**（`trae/DeepSeek-V4-Flash`）：**FINISH / 总体 PASS**（证据完整性门禁通过：跳过 0 / 降级 0 / 超时 0），但业务断言 `min_findings=1` 未通过（analyst 0 findings）。
- **4096 token 预算**（`trae/deepseek-v4.1-flash`）：FINISH，findings=7，溯源 40/40、幻觉率 0.0；但正文有 2 个大额数值无出处，总体 FAIL。
- **4096 token 预算**（`trae/DeepSeek-V4-Flash`）：FINISH，findings=3，溯源 19/19、幻觉率 0.0；但正文有 1 个大额数值无出处，且未按 golden 调用 `schema_search`，总体 FAIL。
- 结论：真实 LLM 路径已能稳定收敛到 FINISH；**全门禁 PASS 仍受模型输出质量（结构化 findings / 正文数值溯源 / 工具选择）限制**，不是超时、mock 或降级问题。

## 三组真实结果

| 模型 | max_tokens | 状态 | findings | 溯源 | 幻觉率 | 总体 | 主要缺口 | 耗时 |
|---|---:|---|---:|---|---:|---|---|---:|
| `trae/DeepSeek-V4-Flash` | 1024 | FINISH | 0 | 0/0 | None | **PASS** | 断言 `min_findings=1` 未过 | 208.4s |
| `trae/deepseek-v4.1-flash` | 4096 | FINISH | 7 | 40/40 | 0.0 | FAIL | 正文 2 个大额数值无出处 | 203.9s |
| `trae/DeepSeek-V4-Flash` | 4096 | FINISH | 3 | 19/19 | 0.0 | FAIL | 正文 1 个大额数值无出处；未调用 `schema_search` | 265.5s |

三组共同配置：`MOCK_LLM=false`、`AGENT_LOOP_ENABLED=false`、`SUPERVISOR_ENABLED=false`、`SELF_CONSISTENCY_ENABLED=false`、`MAX_REPLANS=0`、`LLM_NO_FALLBACK=true`、`PIPELINE_WALL_DEADLINE_S=900`、`EVAL_CASE_WALL_DEADLINE_S=900`。

## 报告

- `docs/progress/eval-real-20261226-q_region_top.md`（1024，总体 PASS）
- `docs/progress/eval-real-20261226-q_region_top-4096.md`（deepseek-v4.1-flash，4096）
- `docs/progress/eval-real-20261226-q_region_top-4096-deepseek.md`（DeepSeek-V4-Flash，4096）

## 失败/负结果记录

- 首次尝试（未限制 replan / self-consistency）：600s 墙钟熔断，报告 TIMEOUT；真实调用本身正常（planner 115s、analyst 3 路并行 42-66s、reflection 19s，随后又触发 2 轮 replan）。
- `AGENT_LOOP_ENABLED=true` + `AGENT_LOOP_MAX_ITERATIONS=1`：模型单轮发出 4 个工具调用后达到迭代上限，状态 FAILED，未作为最终结果。
- 结论：要消除 `min_findings` / 正文溯源 / 工具选择缺口，需要继续修 analyst 结构化输出解析与 reporter 数值约束，而不是放宽断言。

## 复跑命令

```powershell
$env:LLM_API_KEY = $env:DSH_GATEWAY_API_KEY
$env:LLM_BASE_URL = "http://127.0.0.1:8326/v1"
$env:LLM_MODEL = "trae/DeepSeek-V4-Flash"
$env:LLM_FALLBACK_MODELS = '["trae/deepseek-v4.1-flash"]'
$env:MOCK_LLM = "false"
$env:AGENT_LOOP_ENABLED = "false"
$env:SUPERVISOR_ENABLED = "false"
$env:SELF_CONSISTENCY_ENABLED = "false"
$env:MAX_REPLANS = "0"
$env:LLM_NO_FALLBACK = "true"
$env:LLM_MAX_TOKENS = "1024"
$env:PIPELINE_WALL_DEADLINE_S = "900"
$env:EVAL_CASE_WALL_DEADLINE_S = "900"
.venv\Scripts\python.exe -m app.eval.runner --mode real --ids q_region_top --out docs/progress/eval-real-20261226-q_region_top.md
```

## 2026-12-29 生产侧护栏（已落地，待真实复跑）

- 固定流水线 `run_reporter` 末尾新增两道护栏：
  - `report_grounding.apply_report_grounding_guard`：复用 `app.core.grounding.ungrounded_numbers`（与 eval 的 `max_ungrounded_numbers` 同口径），把正文里无出处的大额数值替换为 `[数值待核实]` 并在报告顶部显式披露；原始命中清单写入 `metadata["report_grounding"]`。
  - `report_fold.backfill_findings_from_report`：findings 为空时从报告结论标题回填，metadata 键 `report_fold`；与单循环 / supervisor 共用同一抽取实现。
- 回归：阻塞门 **2262 passed / 26 skipped / 289 deselected / 0 failed**。
- 真实 LLM 复跑尝试：本地 DSH 网关 `http://127.0.0.1:8326/v1` 连接被拒（`APIConnectionError`），未产生有效结果；网关恢复后按下方命令复跑 1024 / 4096 两组。

## 2027-01-01 计划级 schema 发现 + 三组真实 checkpoint 离线回放

- full 模式计划完全没有 `schema_search`、且含模型自写 SQL 的 `freeform` 步骤时，执行器先补一次真实 `schema_search`（`ensure_plan_schema_discovery`，metadata 记 `reason=plan_missing_schema_search`）；`sql_query` 的确定性计划仍由原 `ensure_schema_discovered` 兜底，不额外加步骤。
- 用三组真实 checkpoint 离线回放验证（不调 LLM）：
  - 1024 组 `eval_q_region_top_a1900a`：findings 0 → 4，正文无源大额数值 0。
  - 4096 `deepseek-v4.1-flash` `eval_q_region_top_b59c4e`：无源大额数值 2 → 0（`126,859.51`、`127,351.10` 被标记）。
  - 4096 `DeepSeek-V4-Flash` `eval_q_region_top_405f25`：无源大额数值 1 → 0（`254,210.61`），并补上缺失的 `schema_search`。
- 真实 LLM 复跑仍被网关上游阻塞：`trae/*` 429，其它多数 provider 502；未产生新的有效真实结果。
- 回归：阻塞门 **2267 passed / 26 skipped / 289 deselected / 0 failed**。
