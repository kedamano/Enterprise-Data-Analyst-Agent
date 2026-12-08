# Eval 开关矩阵 + 误报率 + 回归分类（运维注记）

> 目的：把"我写了功能"变成"功能有正收益"，并让全量回归的噪音可归档、可复现，
> 不必每次人工分辨"是新回归还是老噪音"。

## 1. 开关矩阵 runner（EVAL-MATRIX/01）

代码：`app/eval/switch_matrix.py`（CLI `python -m app.eval.switch_matrix`）。

逐组合在 golden 子集上跑 `evaluate()`，汇总同一套 metrics 成对比表：
finish 率 / 溯源率 / 幻觉率 / badcase / 成本 / 时延 / 误报率，落 JSON + Markdown。

```powershell
# 结构自检（零 key，验证矩阵与开关注入）
python -m app.eval.switch_matrix --mode mock --ids q_revenue_diag --out-dir data/switch_matrix_mock

# 真实收益证据（需 LLM_API_KEY；--cooldown 防限流）
python -m app.eval.switch_matrix --mode real --ids q_revenue_diag,q_region_top \
  --out-dir data/switch_matrix_real --cooldown 5
```

矩阵默认 12 组合：全关基线 + 9 个开关单开 + `accept_full_link` + `review_full_blind`。
比率分母 0 渲染为 `—`（未定义 ≠ 0，与 `hallucination_rate` 同一条纪律）。

### EVAL-MATRIX/02 防级联熔断（实测踩坑）

真实跑首次暴露：基线 82s 正常（finish 1.0），后续 11 个组合全 ~14s 短路、finish 0，
日志刷 `circuit OPEN: short-circuiting`。

根因：每个 LLM 实例自带熔断器（`cb_failure_threshold=5` / `cb_recovery_timeout_s=60`，
`OpenAILLM._breaker`、`StageLLM` 的 tier routers + `_legacy` 各一份）。逐组合连跑触发上游
限流 → 熔断打开 → 60s recovery 窗口远大于单组合耗时 → 后续组合全部短路降级成 Mock，
只剩第一个组合有效。

修复：每个组合前 `reset_llm()`（`OpenAILLM`/`StageLLM` 都缓存在同一个全局 `_llm`，
一次 reset 全部重建为新熔断器），让每个组合拿到公平一次机会；real 模式加 `--cooldown`
组合间退避。mock 模式的耗时对比（基线 13.9s vs 开关 ~9.1s）是**缓存/流程差异，不证明真实收益**。

## 2. ACCEPT/01 误报率测量（ACCEPT-02）

`CaseOutcome` 新增 `acceptance_failed` / `acceptance_coverage`（runner.py:104），从
`state.metadata["acceptance_gate"]` 读，只读不重跑 audit，fail-open。
`acceptance_false_positive(report)` 交叉 `acceptance_failed>0` 与 `reflect_decision=="PASS"`
统计误报率。这是决定"验收门禁是否从披露收紧到 BLOCK"的唯一依据。

**离线测量结论**：frozen 模式（零 key）+ 开 `acceptance_gate_reflection_link` 跑全 20 用例，
结果 `gate_triggered=0` → 误报率分母 0（`null`）。当前 frozen 快照集全为正常场景，
**不含会触发 acceptance_gate 的对抗用例**，纯 frozen 离线测不出误报率。

要拿到误报率：真实跑（含对抗用例 r_*/a_dq_*）或专门构造触发 gate 的 frozen 对抗快照。

## 3. 回归失败分类（原 ~65 → 51 failed）

### 3.1 环境缺包（18 个，零代码回归，已修）
`sqlglot` 在 `requirements.txt:28` 声明但 venv 未装 → AST guard 按 fail-open 放行所有 SQL
→ `tests/test_sql_ast_guard.py` 18 个对抗用例全红。装上即全绿：

```powershell
.\.venv\Scripts\python.exe -m pip install "sqlglot>=23.0" --no-deps
# → test_sql_ast_guard.py 40/40 全绿
```

### 3.2 测试隔离污染（多数"失败"的真根因）
全量跑失败、单文件/隔离组跑转绿 → 典型**跨测试状态泄漏**（cache / `short_term._store` /
response_cache / semantic_cache 未隔离）。

- `test_stage_llm.py`：单跑 7/7 绿。`pytest-randomly` **根本没装**，`-p no:randomly` 是
  空操作——所谓 "ordering flake" 实为**执行顺序污染**，不是随机插件。
- `test_semantics.py::test_collect_failure_is_not_fatal`：曾"单跑也红"，真因是 `data/`
  下被 `create_engine` 物化出 0 字节 `__missing__.db`，静默变"空库"让"数据源不存在"前提
  失效。已改用 `tmp_path` 保证路径绝对不存在（测试自污染，非代码回归）。
- 隔离重跑验证：8 个疑似文件合跑 → 1 failed / 65 passed（大量全量红转绿）。

隔离 fixture 模式（新测试应照抄）：`get_settings.cache_clear()` + `reset_llm()` +
`short_term._store.clear()`（见 `tests/test_semantics.py` 的 `sem_env`）。

### 3.3 真回归 / 真实 API 依赖
权威清单见 `data/_pytest_full.txt`（`pytest tests -q -p no:randomly --tb=no -rf
--ignore=test_agent_real.py --ignore=test_eval_frozen.py`，~11min）。
`test_agent_real.py` 打真实 API，慢且不稳，归真实 API 依赖，不进 CI 阻塞。

**下一步建议**：对隔离污染类，逐文件补隔离 fixture 或加 autouse 清理；对确认真回归，
从 `data/_pytest_full.txt` 逐条立 issue。清理前 switch-matrix eval 每次跑都要人工分辨噪音。

## 4. 第四轮落地：复核器 + 对抗子集 + 阈值自适应 + quarantine

### 4.1 ACCEPT-03 严格口径复核器（A）
`app/eval/runner.py` 把 `_ground_numbers` 的索引逻辑抽成 `_ground_index()`，新增
`_value_grounded()` / `_gate_gap_claims()` / `acceptance_gate_recheck()`。复核器读
`state.metadata["acceptance_gate"]`，用**严格口径**交叉出 false_positive / false_negative
（而非 ACCEPT-02 那种"gate 判了但 Reflection PASS"的弱口径）。

`CaseOutcome` 新增 `gate_strict_ungrounded` / `gate_false_positive` / `gate_false_negative`，
聚合 metrics：`acceptance_gate_triggered` / `acceptance_gate_false_positive_rate` /
`acceptance_gate_false_negative_rate`（分母 0 → None，未定义 ≠ 0）。

关键修复：复核器最初误用了未导入的 `sources._is_numeric`，NameError 被 except 兜住
（fail-open 静默退化成不复核）；改用本模块已有的 `_as_float(str(...)) is None` 判数。

测试 `tests/test_acceptance_gate_accuracy.py`（8 条）抓出一个结构性漏检：编造数字 +
写 `sql_id=step_5` 即判 pass（`resolve_sql_source` 只要存在就过，不看值是否真溯源）。

### 4.2 EVAL-MATRIX/03 对抗子集纳入矩阵（C）
`app/eval/switch_matrix.py` 新增 `suite="all"|"control"|"adversarial"` 参数，
`adversarial_ids()` / `resolve_ids()` 纯函数按 tag 选子集；CLI 加 `--suite`。

理由：普通查询场景（`q_revenue_diag` 等）几乎不触发 gate / review，这些安全类开关
在普通子集上**显不出收益**。对抗子集（`r_*` / `a_dq_*` / `a_missing_column_*`）才是
它们的正面战场。

### 4.3 GATE-BLOCK/01 门禁阈值自适应（D）
`app/config.py`：`acceptance_gate_block_enabled=False`（默认关）、
`acceptance_gate_block_fp_threshold=0.1`。
`app/core/agents/data_analyst/acceptance_gate.py`：
`gate_block_decision(audit, reflect_decision, false_positive_rate, fp_threshold)` —
- 未跑复核（rate=None）→ 不收紧（披露）；
- 误报率高 → 保持披露；
- 误报率低 → 收紧到 REPLAN；
- 从不放松已判 FAIL。

`nodes.py` 的 `run_reflection` 接入（fail-open，读 `metadata["acceptance_gate_fp_rate"]`
做先验）。这是"从固定开关到按实测校准"的升级：等误报率数据攒够，才敢把 gate 从披露
收紧到硬门禁。

### 4.4 QUAR/01 + QUAR/02 + QUAR/03（B）
- **QUAR/01 conftest 快照恢复**：autouse `_reset_state` 在 setup 抓 Settings 全部字段
  快照，teardown 用 dataclass 字段逐个还原到**当前**实例再 `cache_clear()`。治本
  （持旧引用的代码也看到还原值）而非治标（只换新实例）。
- **QUAR/02 MOCK_LLM 炸弹**：conftest 顶部曾无条件 `os.environ["MOCK_LLM"]="false"`，
  本地 `.env` 有真 key 时，命令行传 `MOCK_LLM=true` 也被覆盖 → 离线 pytest 真打上游
  API 烧钱（实测被扣额度、403 insufficient_user_quota）。改 `setdefault`，
  `test_agent_real` 默认行为不变。
- **QUAR/03 CI 拆分**：`.github/workflows/ci.yml` 离线回归门改 `-m "not quarantine"`
  （阻塞），新增 `quarantine` job `-m quarantine` + `continue-on-error: true`（非阻塞）。
  标记本身按全量 mock baseline 据实补，不照搬旧清单。

### 4.5 已知坑：共享 sample_enterprise.db 损坏
全量 mock 跑出 `database disk image is malformed`，e3/e4/e2 全红（单跑转绿）。
根因是 `data/sample_enterprise.db`（默认 `data_db_url`）被并发 pytest 进程写坏
（SQLite 文件级锁在两个进程同时写时损坏）。重建：

```powershell
# generate_sample.py 幂等 drop & recreate，但库已损坏时 drop 也报 malformed，
# 必须先删文件
python -c "import pathlib; pathlib.Path('data/sample_enterprise.db').unlink(missing_ok=True)"
python -m scripts.generate_sample
```

**防复发（已落地，第五轮）**：`_ensure_sample_db`（conftest session fixture）现会
`PRAGMA integrity_check`，损坏即 unlink + 重建。仍需注意并发全量跑期间不要并行隔离跑
其它测试 —— SQLite 文件级锁在两个进程同时写时仍会损坏，防复发只是兜底，不是许可。

### 4.6 第五轮：QUAR/02 炸弹收尾 + 真回归连修

**QUAR/02 炸弹的变体（本轮实测）**：reporter 测试的 fixture 会
`setenv("MOCK_LLM","false")` + `get_settings().mock_llm=False` 以触发 LLM 分支，teardown
依赖 conftest 的 `_reset_state` 还原。此前 conftest 只做 Settings 字段快照 →
teardown 还原字段到旧实例 → `cache_clear()` 换新实例时**新实例又从 .env 重读**
`mock_llm=False`（.env 有真 key）→ 下一个测试 `get_llm()` 走真客户端，
全量跑实测被扣 $3.16（403 insufficient_user_quota，烧钱而非静默 mock）。

治本：`_reset_state` teardown 在 `cache_clear()` **之后**检查 `os.environ["MOCK_LLM"]`，
若显式为真则把 `get_settings().mock_llm=True` 强制写回新实例 —— 让环境变量的意图
在每次 teardown 后都最后落地一次，是兜底闸而非绕过通道。

**第四轮"真回归"清单复核**：本轮重跑发现第四轮标记的 6 个"真 bug"里，
plan_sql_contract / eval_badcase / datasource_store / prompt_protocol 实为**隔离污染**
（小组合或单跑全绿），只有 replay + parallel_executor 的 `_clear_tool_overrides`
栈帧断言是**真回归**（ContextVar 栈结构升级后测试未跟上）。修的仍是真 bug，
但根因分类应据实更正 —— 隔离污染 vs 真回归的边界，靠单跑 + 组跑交叉才能划清。

**本轮连修的真问题**：

- **arch_07 Windows 句柄**：KnowledgeStore 的 22 处 `sqlite3.connect(self.db)` 用
  `with _lock, ... as c` —— `with conn` 只保证 commit/rollback，不 close；
  Windows 上连接对象被 GC 前一直持有句柄，`TemporaryDirectory` 清理会撞
  `PermissionError: WinError 32`。治本：抽 `KnowledgeStore._connect()` helper，
  `@contextmanager` + `try/finally: conn.close()`，22 处调用点统一走 helper。
- **frontend_collab 真缺陷**：`playwright.config.ts` 的 `timeout: 30_000` 小于
  `badges.spec.ts` 里 `expect(...).toBeVisible({ timeout: 90_000 })` —— 用例 30s 被
  掐断，90s 永远等不到（必现 flake）。提到 `timeout: 120_000`。
- **budget_corruption**：测试 `monkeypatch.setenv` 后未 `get_settings().cache_clear()`，
  `/health` 读到的是真实 budget.db 而非临时损坏库。补 `cache_clear()` 前后。
- **plan_sql_contract body 膨胀**：库里 12 个同名"营收口径规范"技能目录被
  `match_catalog` 全命中，`active_skills` + `disclosed_capabilities` **重复注入同一段**
  技能长文，把 task_context 撑到 6270 > 6000 阈值。修：planner 侧
  `disclosed_capabilities` 排除 skill 类命中（技能内容由 `active_skills` 独家承担），
  渲染层加按名称去重。

**剩余失败（本轮据实记录）**：mock 全量仍有 45 failed（此前 48），全部是
**全量 ordering 污染**：单跑或小组合（20-30 个文件）全绿，只在完整 2100+ 用例
大进程里红。这些文件在第四轮被误判为"真 bug"，本轮已逐个复核更正。

**下一步**：这 45 个文件据实打 `@pytest.mark.quarantine`（CI 已拆分阻塞 / 非阻塞 job），
但**打标记前必须逐个确认**：是"真回归被某个前置污染"（修前置，不打标记）还是
"纯粹顺序敏感的历史噪音"（打标记下沉 quarantine job）。本轮已修 6 个真回归，
不照搬旧清单。
### 4.7 第六轮：quarantine 标记语法回归 + GATE-BLOCK/01 校准闭环

**QUAR/03 打标记自身引入的 8 个语法回归（本轮最重要修复）**：给 8 个文件
（prompt_guard / review_agent / self_consistency / semantics_score / stage_llm /
supervisor / supervisor_contract / tracing）插入 `pytestmark = pytest.mark.quarantine`
时，**标记被插进了多行 import 语句的括号内部**——`from x import (` 之后、项列表之前，
把 `PromptGuard,` 等项挤成了孤立缩进块，直接 `SyntaxError`。表现是
`--collect-only` 报 8 个 collection error（整文件无法收集，比用例失败更严重——
连"这些测试存在"这件事都被破坏）。

治本（无脚手架、可复用）：写一段 **Python AST 校验器**（约 20 行），
遍历 `tests/test_*.py` 的 `ast.parse`，对模块体里的 `Assign` 节点检查目标是否为
`pytestmark`。它一次性抓出全部 8 处，也证明修复后 27 个打标文件全部 AST 合法、
`pytestmark` 都在模块顶层。脚本即校验即删除，不留下需要维护的脚手架。

**复验结论（阻塞门 0 failed）**：修完 8 处语法后重跑
`-m "not quarantine"` → **1859 passed, 25 skipped, 265 deselected, 0 failed**。
下沉闭环两半都验通：阻塞门 `-m "not quarantine"` 与 quarantine job `-m quarantine`
（265 条正常收集）相加 = 2183 全量，标记分区无重叠无遗漏。

**GATE-BLOCK/01 死链修复（第 4 项真实缺口）**：`run_reflection` 读
`metadata["acceptance_gate_fp_rate"]`，但全代码库无任何地方写入它 → 自适应收紧恒走
`None → 不收紧`，是**永远不会触发的开关**。两个连带问题：

1. **误报率来源**：单条线上请求给不出比率，真值必须由 ACCEPT-03 对抗快照回放
   离线测出。治本：新增 `acceptance_gate_block_calibrated_fp_rate`（config，默认
   None），由 `switch_matrix suite=adversarial` 的
   `acceptance_gate_false_positive_rate` 校准后配置。优先级：本轮 metadata 显式注入
   > 离线校准先验 > None（不收紧）。没测过误报率就绝不收紧，是有意的保守。
2. **收紧被 LLM 结果冲掉**：block 原本在 `_llm_model` **之前**改旧 reflection 对象，
   但 `_llm_model` 返回的**新对象**会整体覆盖 `state.reflection` → 收紧决策丢失。
   与 E4 质量门（操作 LLM 返回的 `refl`）不同。治本：收紧改为**延迟落地**——
   block 块只算出 `new_dec` 存入 `_pending_acceptance_tighten`，等 `_llm_model`
   之后、`state.reflection = refl` 前应用到 `refl` 上。

**顺带修出 Python 3.14 跨版本 bug**：`_base_dec = str(reflection.decision)` 在
3.11+ 返回 `'ReflectionDecision.PASS'` 而非 `'PASS'`（StrEnum 行为变化），使
`gate_block_decision` 的 `reflect_decision == "PASS"` 判定**恒假**——即使接入校准
先验也永不收紧。修：取 `getattr(raw, "value", raw)` 得到真实 `'PASS'`。
已排查 gate.py / caliber.py：它们直接用枚举对象做 `_DECISION_RANK` key，
不 `str()` 转换，不受影响；block 这处是唯一隐患。

**新加测试**：`test_block_none_calibrated_keeps_pass`（未校准 → 不收紧，保守对照）+
`test_block_calibrated_prior_tightens_to_replan`（校准先验误报率低 → 收紧到 REPLAN，
打通死链后的关键路径）。

**测试自身引入的隔离污染（本轮踩坑）**：新 helper
`_pass_state_with_failed_audit` 里直接 `nodes_mod._llm_model = lambda...` 覆盖
模块级函数且未恢复 → acceptance_gate_link 与 e4/e5 合跑时报
`ReflectionResult.clarification_questions` AttributeError（5 个 e4/e5 用例被殃及），
**单跑两个文件却全绿**——典型的"改了模块全局状态不还原"污染。治本：改用
`monkeypatch.setattr(nodes_mod, "_llm_model", ...)`，测试结束自动恢复。
合跑复核 87 passed。教训：测试里凡是改模块属性，必须走 monkeypatch，
直接赋值就是埋隔离炸弹。

**针对性回归**：`-k "acceptance or reflection or block or rigor or caliber or gate"`
→ **268 passed, 12 skipped, 0 failed**。本轮代码改动（config 字段 + nodes 收紧
延迟落地 + 测试）稳定。

**下一步**：
- 对抗快照录制（第 1 项）与对抗子集矩阵跑（第 3 项）需真实 LLM key，代码已就位
  （`adversarial_ids()` + `resolve_ids(suite="adversarial")`），待 key 跑出
  `acceptance_gate_false_positive_rate` 实测值后回填 `calibrated_fp_rate`。
- 校准闭环打通后，可据实测误报率决定是否把验收门禁从"披露"收紧到 BLOCK——
  这是把 gate 从"写了"变成"敢收紧"的最后一步。
