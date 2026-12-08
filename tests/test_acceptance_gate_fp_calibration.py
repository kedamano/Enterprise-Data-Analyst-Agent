"""ACCEPT-03：验收门禁误报率 / 漏报率离线校准（GATE-BLOCK/01 前置证据）。

背景（第六轮结论）：纯 frozen 20 用例全是正常场景，``gate_triggered=0``，
误报率分母为 0，永远测不出来——这是 acceptance_gate 只能停留在"披露"层、
不敢收紧到 BLOCK 的根因。

本模块构造一批**会触发 gate 的对抗快照**，让误报率/漏报率真正可测。
四态口径（与 ``acceptance_gate_recheck`` 严格对齐）：

- **真阳性 TP**：gate 判 failed，复核也无出处 → gate 判对了。
- **真阴性 TN**：gate 判 pass，复核也有出处 → gate 判对了。
- **真误报 FP**：gate 判 failed，但复核后数值其实有出处 → gate 判错了。
- **漏报 FN**：gate 判 pass，但存在查无出处的数值 → gate 漏掉了。

关键结构发现（探针实测）：gate 的 ``resolve_sql_source`` 只认
``tool in {sql_query, freeform}`` 的 SUCCESS 步骤；而复核的 ``_value_grounded``
出处索引来自**任意 SUCCESS 工具输出**。二者口径差异产生真误报：
**evidence.sql_id 指向 SUCCESS 的非 SQL 工具步骤（如 dataset_profile）、
且 value 真在其输出里** → gate 判 failed，复核判有出处。

零 LLM key，纯函数重放，CI 可跑。
"""
from __future__ import annotations

from app.core.agents.data_analyst.acceptance_gate import (
    audit_findings,
    disclosure_note,
    gate_block_decision,
)
from app.core.agents.data_analyst.state import Evidence, Finding, ToolResult
from app.eval.runner import acceptance_gate_recheck


def _step(step_id: str, tool: str, rows: list[dict], status: str = "SUCCESS"):
    return ToolResult(
        step_id=step_id, tool=tool, status=status,
        input={"sql": "SELECT 营收 FROM t"} if tool == "sql_query" else {},
        output={"rows": rows, "row_count": len(rows)},
    )


def _finding(text: str, value, sql_id: str | None) -> Finding:
    return Finding(finding=text, evidence=[Evidence(value=value, sql_id=sql_id)])


# --- 对抗快照批次：每条 = (结果集, findings)，可重放、零 key ---

def _snapshot_true_positive():
    """TP：编造数字 + sql_id 悬空 → gate 判 failed 正确，复核也无出处。"""
    results = [_step("step_3", "sql_query", [{"区域": "华东", "营收": 100}])]
    findings = [_finding("编造的大数", 999999, "step_missing")]
    return results, findings


def _snapshot_true_negative():
    """TN：数字真的在 SUCCESS sql_query 输出里 → gate pass 正确。"""
    results = [_step("step_3", "sql_query", [{"营收": 1245000}])]
    findings = [_finding("华东营收", 1245000, "step_3")]
    return results, findings


def _snapshot_false_positive():
    """FP：sql_id 指向 SUCCESS 非 SQL 工具（dataset_profile）、value 在其输出里
    → gate 判 failed（tool 口径），复核判有出处（任意工具口径）→ 真误报。"""
    results = [
        _step("step_1", "schema_search", []),
        _step("step_2", "dataset_profile", [{"营收": 1245000}]),
        _step("step_3", "sql_query", [{"区域": "华东", "营收": 100}]),
    ]
    findings = [_finding("营收 124.5 万", 1245000, "step_2")]
    return results, findings


def _snapshot_false_negative():
    """FN：编造数字 + 写有效 sql_id（step_3 输出里没这个数）→ gate 判 pass
    （resolve_sql_source 存在即过），复核抓出查无出处 → 漏报。"""
    results = [_step("step_3", "sql_query", [{"区域": "华东"}, {"区域": "华南"}])]
    findings = [_finding("华东营收", 1245000, "step_3")]
    return results, findings


def _classify(results, findings, any_tool: bool = False,
              strict: bool = False) -> dict:
    """对一条快照跑 gate + 复核，归入 TP/TN/FP/FN 四态。

    ``any_tool`` / ``strict`` 透传给 gate，用于验证两条修复对误报/漏报的实际影响。
    """
    audit = audit_findings(findings, results, strict=strict, any_tool=any_tool)
    re = acceptance_gate_recheck(audit, results, findings)
    gate_failed = re["gate_failed"] > 0
    if gate_failed:
        label = "FP" if re["false_positive"] else "TP"
    else:
        label = "FN" if re["false_negative"] else "TN"
    return {"label": label, "audit": audit, "recheck": re}


def _calibrate(batch: list[tuple[str, tuple]]) -> dict:
    """对快照批次算误报率/漏报率（零 key、可重放）。"""
    rows: list[dict] = []
    counts = {"TP": 0, "TN": 0, "FP": 0, "FN": 0}
    for name, (results, findings) in batch:
        out = _classify(results, findings)
        counts[out["label"]] += 1
        rows.append({"name": name, **out})
    gate_triggered = counts["TP"] + counts["FP"]  # gate 判 failed 的总数 = 分母
    fp_rate = (round(counts["FP"] / gate_triggered, 3)
               if gate_triggered else None)
    gate_passed = counts["TN"] + counts["FN"]  # gate 判 pass 的总数 = 漏报分母
    fn_rate = (round(counts["FN"] / gate_passed, 3) if gate_passed else None)
    return {
        "rows": rows,
        "counts": counts,
        "gate_triggered": gate_triggered,
        "gate_passed": gate_passed,
        "false_positive_rate": fp_rate,
        "false_negative_rate": fn_rate,
    }


def _adversarial_batch() -> list[tuple[str, tuple]]:
    return [
        ("true_positive_fabricated_dangling_id", _snapshot_true_positive()),
        ("true_negative_grounded_sql", _snapshot_true_negative()),
        ("false_positive_non_sql_tool_source", _snapshot_false_positive()),
        ("false_negative_valid_id_value_absent", _snapshot_false_negative()),
    ]


# --- 单条四态 ---

def test_true_positive_fabricated_dangling_id():
    """编造数字 + sql_id 悬空 → gate 判 failed 是对的（复核也无出处）。"""
    out = _classify(*_snapshot_true_positive())
    assert out["label"] == "TP", out["recheck"]
    assert out["recheck"]["gate_failed"] == 1
    assert out["recheck"]["false_positive"] is False


def test_true_negative_grounded_sql():
    """数字真在 SUCCESS sql_query 输出里 → gate pass 是对的。"""
    out = _classify(*_snapshot_true_negative())
    assert out["label"] == "TN", out["recheck"]
    assert out["recheck"]["gate_failed"] == 0
    assert out["recheck"]["false_negative"] is False


def test_false_positive_non_sql_tool_source():
    """sql_id 指向 SUCCESS 非 SQL 工具且 value 在输出里 → gate 判 failed
    但复核有出处 → 真误报。这是 gate 与复核口径差异的结构来源。"""
    out = _classify(*_snapshot_false_positive())
    assert out["label"] == "FP", out["recheck"]
    assert out["recheck"]["gate_failed"] == 1
    assert out["recheck"]["false_positive"] is True


def test_false_negative_valid_id_value_absent():
    """编造数字 + 写有效 sql_id（输出里没这数）→ gate 判 pass（漏报）。"""
    out = _classify(*_snapshot_false_negative())
    assert out["label"] == "FN", out["recheck"]
    assert out["recheck"]["gate_failed"] == 0
    assert out["recheck"]["false_negative"] is True


# --- 批次校准：误报率/漏报率真正可测 ---

def test_calibration_yields_nonzero_rates():
    """对抗批次 gate 触发数 > 0，误报率/漏报率均可测（分母不再为 0）。"""
    cal = _calibrate(_adversarial_batch())
    assert cal["gate_triggered"] >= 1, "对抗批次必须真的触发 gate，否则误报率仍测不出"
    assert cal["false_positive_rate"] is not None
    assert cal["false_negative_rate"] is not None
    # 本批次恰好每态一条 → 误报率 1/2=0.5，漏报率 1/2=0.5
    assert cal["counts"] == {"TP": 1, "TN": 1, "FP": 1, "FN": 1}
    assert cal["false_positive_rate"] == 0.5
    assert cal["false_negative_rate"] == 0.5


def test_fp_rate_feeds_gate_block_calibration():
    """误报率作为 GATE-BLOCK/01 校准先验：0.5 超阈值 → 不收紧，保持披露。"""
    cal = _calibrate(_adversarial_batch())
    fp_rate = cal["false_positive_rate"]
    audit = {"failed": [{"index": 0, "finding": "营收", "unresolved": []}]}
    # 误报率 0.5 > 阈值 0.1 → gate_block_decision 应保持披露、不收紧到 REPLAN
    dec, note = gate_block_decision(audit, "PASS", fp_rate, fp_threshold=0.1)
    assert dec == "PASS"
    assert note is not None and "误报率" in note


def test_low_fp_rate_would_tighten_to_replan():
    """对照：若误报率低（≤阈值）+ gate 判 failed → 收紧到 REPLAN。"""
    audit = {"failed": [{"index": 0, "finding": "营收", "unresolved": []}]}
    dec, note = gate_block_decision(audit, "PASS", 0.05, fp_threshold=0.1)
    assert dec == "REPLAN"
    assert note is not None and "收紧" in note


def test_disclosure_note_present_when_gate_fails():
    """gate 判 failed 时披露文本非空——"披露"层始终生效，收紧是叠加而非替代。"""
    results, findings = _snapshot_false_positive()
    audit = audit_findings(findings, results)
    note = disclosure_note(audit)
    assert note, "gate 判 failed 必须产出披露文本"
    assert "验收门禁" in note


# --- ACCEPT/01 any-tool + strict：修 FP/FN 根因后误报率归零 ---

def test_any_tool_source_eliminates_false_positive():
    """any-tool 口径（与 eval 复核同定义）→ FP 快照不再误判 failed。"""
    results, findings = _snapshot_false_positive()
    # 基线（默认口径）确实是误报
    assert _classify(results, findings)["label"] == "FP"
    out = _classify(results, findings, any_tool=True)
    assert out["recheck"]["gate_failed"] == 0, out
    assert out["recheck"]["false_positive"] is False
    assert out["label"] == "TN"


def test_strict_catches_false_negative():
    """strict 逐字引用门 → FN 快照（编造数字挂有效 sql_id）被抓住。"""
    results, findings = _snapshot_false_negative()
    # 基线（默认口径）确实是漏报
    assert _classify(results, findings)["label"] == "FN"
    out = _classify(results, findings, strict=True)
    assert out["recheck"]["gate_failed"] == 1, out
    assert out["recheck"]["false_negative"] is False
    assert out["label"] == "TP"


def test_any_tool_keeps_true_positive():
    """any-tool 不放松真阳性：悬空 sql_id 仍判 failed（TP 守住）。"""
    results, findings = _snapshot_true_positive()
    assert _classify(results, findings)["label"] == "TP"
    out = _classify(results, findings, any_tool=True)
    assert out["recheck"]["gate_failed"] == 1
    assert out["recheck"]["false_positive"] is False
    assert out["label"] == "TP"


def test_combined_any_tool_plus_strict_zeros_both_rates():
    """any-tool 修 FP + strict 修 FN，组合后批次误报率/漏报率均归零。

    这是把 gate 从"不敢收紧"推向"可收紧到 BLOCK"的量化证据。
    """
    batch = _adversarial_batch()
    cal = _calibrate(batch)
    # 基线（默认口径）：fp=0.5 / fn=0.5，证明修复前确实有问题
    assert cal["false_positive_rate"] == 0.5
    assert cal["false_negative_rate"] == 0.5

    # 修复后：TP/TN 守住，FP 由 any-tool 消除、FN 由 strict 抓住
    counts = {"TP": 0, "TN": 0, "FP": 0, "FN": 0}
    for name, (results, findings) in batch:
        out = _classify(results, findings, any_tool=True, strict=True)
        counts[out["label"]] += 1
    assert counts["FP"] == 0, counts
    assert counts["FN"] == 0, counts
    assert counts["TP"] >= 1 and counts["TN"] >= 1
