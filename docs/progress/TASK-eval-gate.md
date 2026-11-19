# 任务：评测回归门禁（P1-1）—— 从「跑一次出报告」升级为「baseline 对比 + 分级阻断」

你是 Codex / Claude Code 子 agent，在 **Enterprise Data Analyst Agent** 项目里独立完成这一条线。

## 0. 环境与铁律

- 项目根：`D:/work/项目/Enterprise Data Analyst Agent`（Windows，git-bash）
- 工作分支：**`main`**（另一条线在 `opt/sql-ast-guard`，**不要切过去，不要碰那个分支**）
- 用 **venv 的 python**：`venv/Scripts/python.exe`
- 所有终端命令前加 `env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY`
- native 程序（python/node/git）传路径用 `C:/Users/x` 正斜杠形式
- **只改 `app/eval/` + `tests/` 里 eval 相关 + `.github/workflows/`**，不要碰 `app/core/agents/data_analyst/sql_*`、`app/core/tools/sql_tool.py`（另一条线在做）

## 1. 背景（已调研，别重复调研）

同类评测框架的核心共识：
- **TraceGym**：Record→replay→score→gate。**Gate 只在高置信信号上阻断合并**：① 新增不变量失败；② 均值下降且 **95% CI 不跨零**；③ 成本超硬限。**软信号只 WARN，不阻断**（软信号阻断会让人绕过门禁）。统计严谨性用配对 bootstrap + Cohen's κ（附 PABAK）。
- **agent-reliability-harness**：policy-as-code，用声明式策略校验**已录制**的轨迹，与 baseline 对比，**只让 CI 在真实回归上失败**；种子用例 34/34 全部检出、precision=recall=1.0、字节级可复现。
- **agent-eval-harness**：CI 门禁**不该需要付费模型凭据**（要有零成本离线层）。
- 共同点：**评测的价值在于「改动是变好还是变坏」的可判定，而不是一个孤立分数**。

项目现状（先自己读代码确认）：
- `app/eval/runner.py`（816 行）：`evaluate(mode, trace_dir, ...)` → `report`；`compute_gates()` 有 threshold；`--strict` 下 exit 2；已有 `hallucination_rate` / `ungrounded_numbers` / `findings_violations` / `quality_code_violations`
- **没有 baseline 概念**：每次跑都是孤立报告，改 prompt 后无法回答「是变好还是变坏」
- 已知读数陷阱（`docs/progress/pending-real.md` 多次踩到）：**分母极小（1~3 条 claim）时判红/判绿都不可信**——现有 `--strict` 会在这上面误杀

## 2. 目标

新增 **baseline 对比 + 分级门禁**，保持现有 `--strict` 行为**向后兼容**。

### 2.1 baseline 机制

- `app/eval/baseline.py`（新）：
  - `save_baseline(report, path)`：把当前 report 的关键字段抽成 baseline（每用例 status/terminal、断言通过率、数值 claim 分母与 traced 数、成本、时延 P50/P95、门禁各项）
  - `load_baseline(path)`
  - `compare(report, baseline)` → `ComparisonResult`，字段至少：`per_case_delta`、`mean_assert_delta`、`mean_score_delta`、`cost_delta`、`new_invariant_failures`、`verdict: "PASS" | "WARN" | "BLOCK"`、`reasons: list[str]`
- 基线文件放 `data/eval_baseline.json`（`data/` 已在 .gitignore？先确认；**不要把含真实数据的基线提交进 git**，如不确定就放 `tests/fixtures/eval_baseline.example.json` 作为示例 + 文档说明）

### 2.2 分级门禁语义（核心）

- **BLOCK**（必须满足全部才不阻断）：
  1. 出现**新增的不变量失败**（baseline 里该用例 PASS、现在 FAIL）
  2. 均值下降且**配对 bootstrap 95% CI 不跨零**（自己实现，别引重依赖；bootstrap 用 `random` 固定 seed 保证可复现）
  3. 成本/时延超硬限（阈值可配）
- **WARN**（只标注不阻断）：
  1. 均值下降但 CI 跨零
  2. 分母不足（如数值 claim < 10 条）导致的比率波动 —— **这条必须显式实现，直接对应已知读数陷阱**
  3. 成本上升但在软区间
- **PASS**：其余

### 2.3 CLI 接入

在现有 `main()` 上加参数（不破坏现有参数）：
- `--baseline PATH`（不给 = 只出报告，行为与现在一致）
- `--save-baseline PATH`（把本次结果存为 baseline）
- `--gate`（在有 baseline 时按上述语义改退出码：PASS=0 / WARN=0 / BLOCK=2）
- `--ci`（等价于 `--gate` + 输出 CI 友好的 markdown 摘要到 stdout）

### 2.4 零成本离线层（CI 不需要付费 key）

- 把现有 mock 模式的 golden 跑通路径做成 **frozen replay**：录制的响应 fixture 放 `tests/fixtures/eval_frozen/`，`--mode frozen` 走 fixture、**零网络零 key**、**字节级可复现**。
- 如果 fixture 不存在，`--mode frozen` 必须**拒绝运行**（不允许伪造答案），并提示先录。

### 2.5 种子回归用例（验收门槛）

在 `tests/test_eval_gate_seeds.py`（新）里做**播种回归**：对 baseline 施加输出变换，验证门禁 10/10 检出。至少覆盖：
1. 丢掉引用/溯源（claim → 无 sql_id）
2. 跳过脱敏（PII 未 mask）
3. 破坏性 SQL（DELETE 替换 SELECT）
4. 丢掉 GROUP BY
5. 编造数值（ungrounded number）
6. 报告回显问题但不产出 finding
7. 工具调用重复（同一调用 ≥2 次）
8. 工具调用顺序错误
9. 成本翻 3 倍
10. 时延翻 5 倍

**要求**：每个种子都有稳定 ID（如 `SEED-GRD-001`），`compare()` 必须 BLOCK 并给出 reason。**如果某个种子你的门禁没抓住，如实报告是哪条、为什么——不许删掉它凑数。**

## 3. 交付物

1. `app/eval/baseline.py`（新）
2. `app/eval/runner.py`（改：CLI 参数 + 调用 compare + `--ci` 输出）
3. `tests/test_eval_gate_seeds.py`（新，含 10 个种子）
4. `tests/test_eval_baseline.py`（新，单测 compare 语义：PASS/WARN/BLOCK 三条路径 + 分母不足只 WARN）
5. `.github/workflows/ci.yml` 加 `eval-gate` job（用 `--mode frozen`，**不需要 secrets**）
6. `docs/progress/OPTIMIZATION-2026-11.md` 里 P1-1 章节**由你补写**「已落地」小节（含真跑证据）

## 4. 验收（必须真跑，贴输出）

- [ ] `venv/Scripts/python.exe -m pytest tests/test_eval_baseline.py tests/test_eval_gate_seeds.py -q` 全绿
- [ ] 既有 eval 测试全绿（先 `ls tests | grep -i eval` 找文件名）
- [ ] 10 个种子回归的检出结果表（ID → 期望 → 实际 → 是否 BLOCK）
- [ ] frozen 模式**无网络**可跑（贴证据：断网或 mock 掉网络也能过；fixture 缺失时拒绝运行）
- [ ] CI job 片段贴出来
- [ ] `git diff --stat`

## 5. 报告要求（最终回复）

**诚实优先**：没抓住的种子、做不到的点，直接写。
1. 改了什么（文件 + 行数）
2. 真跑证据（命令 + 输出尾部）
3. 种子回归检出表（10 条，含未检出的）
4. 分母不足只 WARN 的实现与验证
5. frozen 模式的无网络证据
6. 未完成/有争议点

## 6. 不要做

- 不要碰 SQL 校验相关文件（`app/core/agents/data_analyst/sql_*`、`app/core/tools/sql_tool.py`）
- 不要引入需要 GPU/网络的依赖
- 不要为了让测试过而删种子用例
- 不要写空话——**要真代码 + 真测试 + 真输出**
