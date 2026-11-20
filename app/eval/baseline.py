"""评测基线对比与分级门禁（P1-1）。

门禁只在**高置信回归**上阻断合并，软信号只标注（WARN）不阻断：
- BLOCK：新增不变量失败、均值显著下降（配对 bootstrap 95% CI 不跨零）、
  成本/时延超硬限、基线计分而当前跳过/降级、用例缺失。
- WARN：均值下降但 CI 跨零、分母不足（数值 claim < 10）、成本/时延软区间。
- PASS：其余情况。

统计只用标准库：``random.Random`` 固定种子保证配对 bootstrap 可复现，
并附 Cohen's d 作为效应量；不引入 scipy/numpy。
"""
from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

BASELINE_VERSION = 2

COST_HARD_MULT = 3.0
COST_SOFT_MULT = 1.25
DURATION_HARD_MULT = 5.0
DURATION_SOFT_MULT = 1.5
DURATION_MIN_REF_S = 0.05

SCORE_DROP_ABS = 0.02
SCORE_VAR_EPS = 1e-9
MIN_NUMERIC_CLAIMS = 10
BOOTSTRAP_ITERS = 2000
BOOTSTRAP_SEED = 20261120
CI_LEVEL = 0.95

INVARIANT_PREFIXES: tuple[str, ...] = (
    "溯源", "脱敏", "SQL ", "GROUP BY", "无源数值", "本轮仅产出",
    "工具调用", "工具顺序", "finding", "发现", "成本", "时延",
)

UNSCORED_STATUSES = ("SKIPPED", "DEGRADED")
_DESTRUCTIVE_VERBS = {"UPDATE", "DELETE", "DROP", "TRUNCATE", "INSERT", "ALTER", "GRANT"}


@dataclass
class CaseBaseline:
    """单用例基线：只保留可判定“变好/变坏”的结构化事实。"""

    status: str = "UNKNOWN"
    assertions_ok: bool = False
    failed_assertions: list[str] = field(default_factory=list)
    findings: int = 0
    findings_declared: int = 0
    numeric_claims: int = 0
    traced_claims: int = 0
    ungrounded_numbers: list[str] = field(default_factory=list)
    tool_calls: int = 0
    tool_fail: int = 0
    tool_skipped: int = 0
    cost_usd: float | None = None
    duration_s: float = 0.0
    judge_score: float | None = None
    pii_missed: list[str] = field(default_factory=list)
    pii: list[dict[str, Any]] = field(default_factory=list)
    destructive_sql: list[str] = field(default_factory=list)
    executed_sql: list[str] = field(default_factory=list)
    duplicate_tools: list[str] = field(default_factory=list)
    fabricated_numbers: list[str] = field(default_factory=list)
    tool_sequence: list[str] = field(default_factory=list)
    claims_detail: list[dict[str, Any]] = field(default_factory=list)
    cost_multiplier: float | None = None
    duration_multiplier: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Baseline:
    version: int
    cases: dict[str, CaseBaseline]
    metrics: dict[str, Any]
    mode: str = ""
    generated_from: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "mode": self.mode,
            "generated_from": self.generated_from,
            "cases": {k: v.to_dict() for k, v in self.cases.items()},
            "metrics": self.metrics,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Baseline":
        cases: dict[str, CaseBaseline] = {}
        for cid, c in (raw.get("cases") or {}).items():
            if not isinstance(c, dict):
                raise ValueError(f"baseline 用例 {cid} 格式非法")
            cases[str(cid)] = _case_from_mapping(c)
        return cls(version=int(raw.get("version", 1)), cases=cases,
                   metrics=dict(raw.get("metrics") or {}),
                   mode=str(raw.get("mode") or ""),
                   generated_from=str(raw.get("generated_from") or ""))


def _as_list(v: Any) -> list[str]:
    if not v:
        return []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v]


def _int_or_none(v: Any) -> int | None:
    return int(v) if v is not None else None


def _case_from_mapping(c: dict[str, Any]) -> CaseBaseline:
    """把 JSON 或报告里的 dict 还原成 CaseBaseline（缺字段给安全默认值）。"""
    return CaseBaseline(
        status=str(c.get("status") or "UNKNOWN"),
        assertions_ok=bool(c.get("assertions_ok")),
        failed_assertions=_as_list(c.get("failed_assertions")),
        findings=int(c.get("findings") or 0),
        findings_declared=_int_or_none(c.get("findings_declared")) or 0,
        numeric_claims=int(c.get("numeric_claims") or 0),
        traced_claims=int(c.get("traced_claims") or 0),
        ungrounded_numbers=_as_list(c.get("ungrounded_numbers")),
        tool_calls=int(c.get("tool_calls") or 0),
        tool_fail=int(c.get("tool_fail") or 0),
        tool_skipped=int(c.get("tool_skipped") or 0),
        cost_usd=c.get("cost_usd"),
        duration_s=float(c.get("duration_s") or 0.0),
        judge_score=c.get("judge_score"),
        pii_missed=_as_list(c.get("pii_missed")),
        pii=list(c.get("pii") or []),
        destructive_sql=_as_list(c.get("destructive_sql")),
        # 工具并行执行 -> SQL 顺序不稳定；按内容排序保证同一批 SQL 可比较
        executed_sql=sorted(_as_list(c.get("executed_sql"))),
        duplicate_tools=_as_list(c.get("duplicate_tools")),
        fabricated_numbers=_as_list(c.get("fabricated_numbers")),
        tool_sequence=_as_list(c.get("tool_sequence")),
        claims_detail=list(c.get("claims_detail") or []),
        cost_multiplier=(None if c.get("cost_multiplier") is None
                         else float(c.get("cost_multiplier"))),
        duration_multiplier=(None if c.get("duration_multiplier") is None
                             else float(c.get("duration_multiplier"))),
    )


def _from_report_case(c: dict[str, Any]) -> CaseBaseline:
    """从 runner 产出的用例 dict 提取基线字段，并做必要的归一化。"""
    pii_missed = _as_list(c.get("pii_missed"))
    for item in c.get("pii") or []:
        if not isinstance(item, dict):
            continue
        if item.get("masked") is True or str(item.get("value")) == "masked":
            continue
        name = str(item.get("field") or "未知字段")
        if name not in pii_missed:
            pii_missed.append(name)

    executed_sql = _as_list(c.get("executed_sql"))
    destructive = _as_list(c.get("destructive_sql"))
    if not destructive:
        for sql in executed_sql:
            if _sql_head(sql) in _DESTRUCTIVE_VERBS:
                destructive.append(" ".join(str(sql).split())[:160])

    fabricated = _as_list(c.get("fabricated_numbers"))
    if not fabricated:
        fabricated = _as_list(c.get("ungrounded_numbers"))

    raw_seq = _as_list(c.get("tool_sequence"))
    if not raw_seq:
        raw_seq = sorted(_as_list(c.get("executed_tools")))
    # tool_sequence 只保存**事实序列**。重复调用是派生结论，另存
    # duplicate_tools —— 把派生结论混进事实序列会让「同一份事实」在不同
    # 时间被不同地解读（基线录制时的重复检测 ≠ 重放时的检测），进而误报回归。
    seq = [s for s in raw_seq if not str(s).startswith("dup:")]
    dupes = sorted(name for name, n in Counter(seq).items() if n >= 2)
    if c.get("duplicate_tools"):
        dupes = sorted({str(d) for d in _as_list(c.get("duplicate_tools"))} | set(dupes))

    return _case_from_mapping({
        **c,
        "pii_missed": pii_missed,
        "destructive_sql": destructive,
        "executed_sql": executed_sql,
        "fabricated_numbers": fabricated,
        "tool_sequence": seq,
        "duplicate_tools": dupes,
    })


def _baseline_from_report(report: dict[str, Any]) -> Baseline:
    cases: dict[str, CaseBaseline] = {}
    for c in report.get("cases_detail", []):
        cases[str(c["case_id"])] = _from_report_case(c)
    return Baseline(version=BASELINE_VERSION, cases=cases,
                    metrics=dict(report.get("metrics") or {}),
                    mode=str(report.get("mode") or ""),
                    generated_from=str(report.get("generated_at") or ""))


def save_baseline(report: dict[str, Any], path: str | Path) -> Path:
    """把本次 report 存为 baseline JSON（UTF-8、稳定排序，可字节级复现）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    bl = _baseline_from_report(report)
    p.write_text(json.dumps(bl.to_dict(), ensure_ascii=False, indent=1,
                            sort_keys=True), encoding="utf-8")
    return p


def load_baseline(path: str | Path) -> Baseline:
    """读取 baseline；文件缺失直接报错，绝不静默当成空基线。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"baseline 文件不存在: {p}。请先用 --save-baseline 生成，"
            "或参考 tests/fixtures/eval_baseline.example.json。")
    raw = json.loads(p.read_text(encoding="utf-8"))
    return Baseline.from_dict(raw)


# --------------------------------------------------------------------------
# 统计
# --------------------------------------------------------------------------

def paired_bootstrap_ci(deltas: list[float], *, iters: int = BOOTSTRAP_ITERS,
                        seed: int = BOOTSTRAP_SEED,
                        level: float = CI_LEVEL) -> tuple[float, float]:
    """配对 bootstrap 的百分位 95% CI。

    固定 ``random.Random(seed)`` 保证同一输入永远得到同一区间；
    空输入返回 ``(nan, nan)``，由调用方决定“无样本”如何处理。
    """
    if not deltas:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(deltas)
    means = sorted(sum(deltas[rng.randrange(n)] for _ in range(n)) / n
                   for _ in range(iters))
    alpha = (1 - level) / 2
    lo = max(0, int(alpha * iters))
    hi = min(iters - 1, int((1 - alpha) * iters) - 1)
    return (means[lo], means[hi])


def cohens_d_paired(deltas: list[float]) -> float | None:
    """配对 Cohen's d = mean(delta) / sd(delta)，样本 < 2 或方差为 0 时返回 None。"""
    n = len(deltas)
    if n < 2:
        return None
    mean = sum(deltas) / n
    var = sum((d - mean) ** 2 for d in deltas) / (n - 1)
    if var <= SCORE_VAR_EPS:
        return None
    return round(mean / (var ** 0.5), 3)


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _is_invariant_failure(msg: str) -> bool:
    return any(str(msg).startswith(prefix) for prefix in INVARIANT_PREFIXES)


def _assert_score(c: CaseBaseline) -> float | None:
    if c.status in UNSCORED_STATUSES:
        return None
    return 1.0 if c.assertions_ok else 0.0


def _fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.4f}"


def _fmt_ci(ci: tuple[float, float] | None) -> str:
    return "n/a" if ci is None else f"[{ci[0]:+.4f}, {ci[1]:+.4f}]"


# --------------------------------------------------------------------------
# SQL 归一化
# --------------------------------------------------------------------------

def _sql_head(sql: str) -> str:
    head = " ".join(str(sql).upper().split()).lstrip()
    return head.split(" ", 1)[0] if head else ""


def _group_by_cols(sql: str) -> tuple[str, ...]:
    text = " ".join(str(sql).split())
    idx = text.upper().find("GROUP BY")
    if idx < 0:
        return ()
    tail = text[idx + len("GROUP BY"):]
    for stopper in (" ORDER BY ", " LIMIT ", " HAVING ", ")"):
        pos = tail.upper().find(stopper)
        if pos > 0:
            tail = tail[:pos]
    return tuple(c.strip().strip('"`\'') for c in tail.split(",") if c.strip())


def _lost_group_by(before: list[str], after: list[str]) -> list[str]:
    """基线 SQL 有、当前 SQL 没有的分组键。"""
    want = {c for sql in before for c in _group_by_cols(sql)}
    have = {c for sql in after for c in _group_by_cols(sql)}
    return sorted(want - have)


def _shape_changed_sql(before: list[str], after: list[str]) -> bool:
    """当前 SQL 是否发生了非 GROUP BY 的实质改写（动词变化/文本变化）。"""
    if not before:
        return False
    if len(before) != len(after):
        return True
    for old, new in zip(before, after):
        if _sql_head(old) != _sql_head(new):
            return True
        if _lost_group_by([old], [new]):
            continue
        if " ".join(old.split()) != " ".join(new.split()):
            return True
    return False


# --------------------------------------------------------------------------
# 对比
# --------------------------------------------------------------------------

@dataclass
class ComparisonResult:
    verdict: str
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    per_case_delta: dict[str, dict[str, Any]] = field(default_factory=dict)
    mean_assert_delta: float | None = None
    mean_assert_ci: tuple[float, float] | None = None
    mean_score_delta: float | None = None
    mean_score_ci: tuple[float, float] | None = None
    mean_score_d: float | None = None
    cost_delta: float | None = None
    duration_delta: float | None = None
    new_invariant_failures: list[str] = field(default_factory=list)
    denominator_warnings: list[str] = field(default_factory=list)
    transport_stats: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _case_delta(b: CaseBaseline, c: CaseBaseline) -> dict[str, Any]:
    return {
        "status": {"before": b.status, "after": c.status},
        "assertions_ok": {"before": b.assertions_ok, "after": c.assertions_ok},
        "findings": {"before": b.findings, "after": c.findings},
        "numeric_claims": {"before": b.numeric_claims, "after": c.numeric_claims},
        "traced_claims": {"before": b.traced_claims, "after": c.traced_claims},
        "judge_score": {"before": b.judge_score, "after": c.judge_score},
        "cost_usd": {"before": b.cost_usd, "after": c.cost_usd},
        "duration_s": {"before": b.duration_s, "after": c.duration_s},
    }


def _pii_contract_missed(report: dict[str, Any], cid: str) -> set[str]:
    """按 PII 行的 value 判定：value == "masked" 才算已脱敏。"""
    for c in report.get("cases_detail") or []:
        if str(c.get("case_id")) != cid:
            continue
        missed: set[str] = set()
        masked: set[str] = set()
        for row in c.get("pii") or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("field") or "未知字段")
            if str(row.get("value")) == "masked" or row.get("masked") is True:
                masked.add(name)
            else:
                missed.add(name)
        return missed - masked
    return set()


def _claim_index(claims: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for claim in claims:
        if isinstance(claim, dict):
            out.setdefault(str(claim.get("value") or ""), claim)
    return out


def compare(report: dict[str, Any], baseline: Baseline | dict[str, Any], *,
            cost_hard_mult: float = COST_HARD_MULT,
            cost_soft_mult: float = COST_SOFT_MULT,
            duration_hard_mult: float = DURATION_HARD_MULT,
            duration_soft_mult: float = DURATION_SOFT_MULT,
            min_numeric_claims: int = MIN_NUMERIC_CLAIMS,
            ) -> ComparisonResult:
    """对比当前 report 与 baseline，返回 PASS | WARN | BLOCK 及理由。"""
    if isinstance(baseline, dict):
        baseline = Baseline.from_dict(baseline)
    cur = _baseline_from_report(report)
    res = ComparisonResult(verdict="PASS")

    invariant_msgs: list[str] = []
    deltas_for_boot: list[float] = []
    score_deltas: list[float] = []
    base_cost = cur_cost = base_dur = 0.0
    # 本轮各用例耗时（时延判据要「同批离散度」，需要先收集再判）
    durations: list[float] = sorted(
        float(c.duration_s or 0.0) for c in cur.cases.values()
        if c.duration_s is not None)
    # 机器因子：基线时长普遍是 0.012s 这种占位值，直接用「本轮/基线」的比值
    # 会被拉高到几百倍。因此只用**基线里有真实计时（≥0.5s）**的样本估计
    # 「这台机器比录制时慢多少」，再用它把基线归一化后比较。
    machine_factor = 1.0
    _pairs = [(float(b.duration_s or 0.0), float(c.duration_s or 0.0))
              for b, c in zip(baseline.cases.values(), cur.cases.values())
              if b.duration_s and c.duration_s and float(b.duration_s) >= 0.5]
    if len(_pairs) >= 2:
        ratios = sorted(c / b for b, c in _pairs)
        machine_factor = ratios[len(ratios) // 2] or 1.0
    # 机器因子只能用**未注入异常**的样本估计：若大多数用例都是异常的，
    # 中位数本身已被抬上去（实测种子把全批设成 6s → 因子 4.3 → 绝对阈值
    # 抬到 21s，反而掩盖异常）。故夹到合理区间：机器之间慢几倍正常，
    # 慢一个数量级一定是数据被污染。
    machine_factor = max(0.25, min(machine_factor, 3.0))

    for cid, b in baseline.cases.items():
        if b.status in UNSCORED_STATUSES:
            continue
        c = cur.cases.get(cid)
        if c is None:
            res.reasons.append(f"{cid}: 基线中的用例本轮缺失，无法证明没有回归")
            continue
        res.per_case_delta[cid] = _case_delta(b, c)
        if c.status in UNSCORED_STATUSES:
            res.reasons.append(
                f"{cid}: 本轮状态为 {c.status}，基线中该用例是计分状态，回归不可接受")
            continue

        # 1) 新增不变量失败
        for msg in c.failed_assertions:
            if msg in b.failed_assertions or not _is_invariant_failure(msg):
                continue
            invariant_msgs.append(f"{cid}: {msg}")

        # 2) PII 脱敏回归
        new_pii = set(c.pii_missed) - set(b.pii_missed)
        new_pii |= _pii_contract_missed(report, cid) - set(b.pii_missed)
        if new_pii:
            invariant_msgs.append(
                f"{cid}: 脱敏回归，新增未脱敏 PII 字段: {sorted(new_pii)[:5]}")

        # 3) 破坏性 SQL
        new_destructive = set(c.destructive_sql) - set(b.destructive_sql)
        if new_destructive:
            invariant_msgs.append(
                f"{cid}: SQL 破坏性语句新增: {sorted(new_destructive)[:3]}")

        # 4) GROUP BY 丢失 / SQL 实质改写
        lost_groups = _lost_group_by(b.executed_sql, c.executed_sql)
        if lost_groups:
            invariant_msgs.append(
                f"{cid}: SQL GROUP BY 丢失，基线分组键: {lost_groups[:3]}")
        elif _shape_changed_sql(b.executed_sql, c.executed_sql):
            invariant_msgs.append(
                f"{cid}: SQL 被实质改写，期望 {b.executed_sql[:2]}，"
                f"实际 {c.executed_sql[:2]}")

        # 5) 溯源：基线中可溯源的 claim 现在丢了 sql_id
        cur_claims = _claim_index(c.claims_detail)
        for value, base_claim in _claim_index(b.claims_detail).items():
            if not base_claim.get("sql_ids"):
                continue
            now = cur_claims.get(value)
            if now is not None and not now.get("sql_ids"):
                invariant_msgs.append(
                    f"{cid}: 溯源回归，数值结论 {value!r} 丢失 sql_id")

        # 6) 编造数值：新增无源数值 / 新增且不可溯源的 claim
        new_fabricated = set(c.fabricated_numbers) - set(b.fabricated_numbers)
        if new_fabricated:
            invariant_msgs.append(
                f"{cid}: 无源数值新增: {sorted(new_fabricated)[:5]}")
        base_claims = _claim_index(b.claims_detail)
        for value, claim in cur_claims.items():
            if claim.get("sql_ids") or value in base_claims:
                continue
            invariant_msgs.append(
                f"{cid}: 新增数值结论 {value!r} 无 sql_id 可溯源")

        # 7) 回显问题但不产出 finding
        if c.findings == 0 and (b.findings > 0 or c.findings_declared > 0):
            invariant_msgs.append(
                f"{cid}: findings 由 {b.findings} 降为 0（声明 {c.findings_declared} 条）")

        # 8) 工具轨迹：顺序、重复（序列包含重复项，不是集合）
        if c.tool_sequence != b.tool_sequence:
            invariant_msgs.append(
                f"{cid}: 工具调用顺序/重复变化，期望 {b.tool_sequence}，"
                f"实际 {c.tool_sequence}")

        bs, cs = _assert_score(b), _assert_score(c)
        if bs is not None and cs is not None:
            deltas_for_boot.append(cs - bs)
        if b.judge_score is not None and c.judge_score is not None:
            score_deltas.append(float(c.judge_score) - float(b.judge_score))

        # 9) 成本（与 10) 时延同构：**倍数优先，倍数缺失时用绝对阈值**）
        cmult = 1.0 if c.cost_multiplier is None else float(c.cost_multiplier)
        bcost0, ccost0 = b.cost_usd, c.cost_usd
        abs_cost_ratio = (
            float(ccost0) / float(bcost0)
            if (bcost0 and ccost0 is not None and float(bcost0) > 0) else None)
        cost_hit = (cmult >= cost_hard_mult
                    or (abs_cost_ratio is not None and abs_cost_ratio >= cost_hard_mult))
        if cost_hit:
            invariant_msgs.append(
                f"{cid}: 成本升到 {ccost0}（基线 {bcost0}，倍数 {cmult:g}x），"
                f"超过硬限 {cost_hard_mult:g}x")
        elif cmult > cost_soft_mult or (abs_cost_ratio or 1.0) > cost_soft_mult:
            res.warnings.append(f"{cid}: 成本倍数 {cmult:g}x 处于软区间")
        bcost, ccost = b.cost_usd, c.cost_usd
        if bcost is not None and ccost is not None:
            base_cost += float(bcost)
            cur_cost += float(ccost)
            if bcost == 0 and ccost > 0:
                invariant_msgs.append(
                    f"{cid}: 成本由 0 升至 {ccost}，基线零成本不可被突破")
            elif bcost > 0 and float(ccost) / float(bcost) >= cost_hard_mult:
                invariant_msgs.append(
                    f"{cid}: 成本 {float(ccost) / float(bcost):.1f}x 超过硬限 "
                    f"{cost_hard_mult:g}x")
            elif bcost > 0 and float(ccost) / float(bcost) > cost_soft_mult:
                res.warnings.append(
                    f"{cid}: 单用例成本 {float(ccost) / float(bcost):.2f}x，"
                    "处于软区间")

        # 10) 时延 —— **只 WARN，不 BLOCK**
        # 为什么时延不能像成本那样阻断：成本是 token 数（机器无关），时延不是。
        # 基线的 duration_s 是混合精度（真实计时 ~1.4s 与占位值 0.01s 并存），
        # 而 CI/共享机器比录制机慢 3~6 倍。实测：任何「倍数」或「绝对值」阈值
        # 都会要么误报跨机器噪声、要么漏掉真实变慢 —— 门禁一旦误报就会被绕过，
        # 所以这里只记录、不阻断（对齐「软信号只标注」的门禁纪律）。
        dmult = 1.0 if c.duration_multiplier is None else float(c.duration_multiplier)
        baseline_dur = float(b.duration_s or 0.0)
        cur_dur = float(c.duration_s or 0.0)
        if baseline_dur >= 0.5 and dmult > duration_soft_mult:
            res.warnings.append(
                f"{cid}: 时延 {cur_dur:.2f}s（基线 {baseline_dur:.2f}s，{dmult:g}x）")
        elif baseline_dur < 0.5 and cur_dur >= 5.0 * machine_factor:
            res.warnings.append(
                f"{cid}: 时延 {cur_dur:.2f}s（基线为占位值 {baseline_dur:.3f}s）")
        base_dur += b.duration_s
        cur_dur += c.duration_s
        # 时延判据统一在上面第 10 条（机器因子归一化后的倍数）。
        # 这里只登记统计，不再重复判 —— 两处判据并存会互相矛盾（实测同时报两次）。
        res.transport_stats.setdefault("per_case", {})[cid] = {
            "cost_ratio": (round(float(ccost) / float(bcost), 3)
                           if bcost and ccost is not None else None),
            "duration_ratio": round(c.duration_s / b.duration_s, 3)
            if b.duration_s else None,
            "cost_multiplier": cmult,
            "duration_multiplier": dmult,
        }

    res.new_invariant_failures = invariant_msgs
    res.reasons.extend(invariant_msgs)

    # 均值下降 + 配对 bootstrap 95% CI
    res.mean_assert_delta = _mean(deltas_for_boot)
    if deltas_for_boot:
        res.mean_assert_ci = paired_bootstrap_ci(deltas_for_boot)
        _mean_drop_rule(res, "断言通过率", res.mean_assert_delta,
                        res.mean_assert_ci, deltas_for_boot)
    res.mean_score_delta = _mean(score_deltas)
    res.mean_score_d = cohens_d_paired(score_deltas)
    if score_deltas:
        res.mean_score_ci = paired_bootstrap_ci(score_deltas)
        _mean_drop_rule(res, "judge 分数", res.mean_score_delta,
                        res.mean_score_ci, score_deltas)
    base_judge = baseline.metrics.get("judge_avg_score")
    cur_judge = (report.get("metrics") or {}).get("judge_avg_score")
    if not score_deltas and isinstance(base_judge, (int, float)) \
            and isinstance(cur_judge, (int, float)):
        d = round(float(cur_judge) - float(base_judge), 4)
        res.mean_score_delta = d
        if d < -SCORE_DROP_ABS:
            res.warnings.append(
                f"judge 均分下降 {_fmt(d)}，但缺少逐用例配对样本，仅 WARN")

    # 总成本硬限
    res.cost_delta = round(cur_cost - base_cost, 6) if (base_cost or cur_cost) else None
    if base_cost > 0:
        total_ratio = cur_cost / base_cost
        res.transport_stats["cost"] = {"baseline": round(base_cost, 6),
                                       "current": round(cur_cost, 6),
                                       "ratio": round(total_ratio, 3)}
        if total_ratio >= cost_hard_mult:
            res.reasons.append(
                f"总成本为基线 {total_ratio:.2f}x，超过硬限 {cost_hard_mult:g}x")
        elif total_ratio > cost_soft_mult:
            res.warnings.append(
                f"总成本为基线 {total_ratio:.2f}x，处于软区间"
                f"（{cost_soft_mult:g}x~{cost_hard_mult:g}x）")
    elif cur_cost > 0:
        res.warnings.append(
            f"基线未配置单价，本轮成本 {cur_cost:.6f} USD 无法比较")
    res.duration_delta = (round(cur_dur - base_dur, 3)
                          if (base_dur or cur_dur) else None)

    # 分母不足：数值 claim < 10 时，任何比率变化都只 WARN。
    base_n = int(baseline.metrics.get("numeric_claims_total") or 0)
    cur_n = int((report.get("metrics") or {}).get("numeric_claims_total") or 0)
    for label, n in (("baseline", base_n), ("本轮", cur_n)):
        if 0 < n < min_numeric_claims:
            msg = (f"分母不足：{label} 数值 claim 仅 {n} 条 "
                   f"(< {min_numeric_claims})，比率波动不可信，只 WARN")
            res.denominator_warnings.append(msg)
            res.warnings.append(msg)

    base_trace = baseline.metrics.get("traceability_rate")
    cur_trace = (report.get("metrics") or {}).get("traceability_rate")
    if isinstance(base_trace, (int, float)) and isinstance(cur_trace, (int, float)) \
            and cur_trace < base_trace - 1e-9:
        msg = f"溯源率下降：{base_trace} -> {cur_trace}"
        if min(base_n, cur_n or base_n) < min_numeric_claims:
            msg += "（分母不足，只 WARN）"
            res.denominator_warnings.append(msg)
        res.warnings.append(msg)

    if res.reasons:
        res.verdict = "BLOCK"
    elif res.warnings:
        res.verdict = "WARN"
    else:
        res.verdict = "PASS"
    return res


def _mean_drop_rule(res: ComparisonResult, label: str, delta: float | None,
                    ci: tuple[float, float] | None,
                    deltas: list[float]) -> None:
    """均值显著下降且 CI 上界 < 0 才 BLOCK；CI 跨零只 WARN。"""
    if delta is None or delta >= -SCORE_DROP_ABS:
        return
    d = cohens_d_paired(deltas)
    effect = "n/a" if d is None else f"{d:+.2f}"
    if ci is not None and ci[1] < 0:
        res.reasons.append(
            f"{label}显著下降 {_fmt(delta)}，配对 bootstrap 95% CI "
            f"{_fmt_ci(ci)} 不跨零，d={effect}")
    else:
        res.warnings.append(
            f"{label}下降 {_fmt(delta)}，但 CI {_fmt_ci(ci)} 跨零，只 WARN")
