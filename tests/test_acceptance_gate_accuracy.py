"""ACCEPT-03：验收门禁严格口径复核（误报率 / 漏报率真正可测）。

背景：resolve_sql_source 只验证 sql_id 指向一条 SUCCESS SQL **存在**，不验证
evidence.value 是否真的在那条 SQL 输出里——"编造数字 + 写 sql_id=step_5"也能判
pass。本复核器用 _ground_numbers 同源出处真值重判，抓出 gate 的结构性漏检。

覆盖：① 漏报（gate 判 pass 但数值查无出处）；② 正常溯源不误报；③ 编造数字 +
写 sql_id → gate 漏报被抓；④ GATE-BLOCK/01 阈值自适应决策（None 不收紧 /
高误报不收紧 / 低误报收紧到 REPLAN / 从不放松 FAIL）。
"""
from __future__ import annotations

from app.core.agents.data_analyst.acceptance_gate import (
    audit_findings,
    gate_block_decision,
)
from app.core.agents.data_analyst.state import Evidence, Finding, ToolResult
from app.eval.runner import acceptance_gate_recheck


def _sql_step(step_id: str, rows: list[dict]):
    return ToolResult(
        step_id=step_id, tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT 营收 FROM t"},
        output={"rows": rows, "row_count": len(rows)},
    )


def _finding(text: str, value, sql_id: str | None) -> Finding:
    return Finding(finding=text, evidence=[Evidence(value=value, sql_id=sql_id)])


def test_recheck_catches_fabricated_number_with_valid_sql_id():
    """编造数字 + 写 sql_id=step_5（真实 SQL 输出里没这个数）→ gate 判 pass，
    复核器抓出漏报（false_negative=True）。这正是 D54 那版基线的洞。"""
    results = [_sql_step("step_5", [{"name": "华东"}, {"name": "华南"}, {"name": "西部"}])]
    findings = [_finding("华东营收", 1245000, "step_5")]
    audit = audit_findings(findings, results)
    assert audit["failed"] == [], "gate 结构性漏检：编造数字 + 有效 sql_id 判 pass"
    re = acceptance_gate_recheck(audit, results, findings)
    assert re["gate_failed"] == 0
    assert re["strict_ungrounded"] == 1
    assert re["false_negative"] is True


def test_recheck_no_false_alarm_on_grounded_number():
    """数值真的在 SQL 输出里 → 复核器不判漏报（false_negative=False）。"""
    results = [_sql_step("s1", [{"营收": 1245000}])]
    findings = [_finding("华东营收", 1245000, "s1")]
    audit = audit_findings(findings, results)
    assert audit["failed"] == []
    re = acceptance_gate_recheck(audit, results, findings)
    assert re["strict_ungrounded"] == 0
    assert re["false_negative"] is False
    assert re["false_positive"] is False


def test_recheck_false_positive_when_gate_failed_but_value_grounded():
    """gate 判 failed，但复核后发现数值其实有出处 → false_positive=True。"""
    results = [_sql_step("s1", [{"营收": 100}])]
    # gate 判 failed：sql_id 指向不存在的步骤
    findings = [_finding("营收", 100, "step_missing")]
    audit = audit_findings(findings, results)
    assert audit["failed"], "gate 应判 failed（sql_id 悬空）"
    # 复核时给出更全的结果集（如重跑后补齐）→ 数值其实有出处
    fuller = results + [_sql_step("step_missing", [{"营收": 100}])]
    re = acceptance_gate_recheck(audit, fuller, findings)
    assert re["gate_failed"] == 1
    assert re["false_positive"] is True


def test_gate_block_decision_none_fp_no_tighten():
    """无误报数据（fp_rate=None）→ 不收紧，保持原决策。"""
    audit = {"failed": [{"index": 0, "finding": "营收", "unresolved": []}]}
    dec, note = gate_block_decision(audit, "PASS", None)
    assert dec == "PASS"
    assert note is None


def test_gate_block_decision_high_fp_keeps_disclosure():
    """误报率超阈值 → 保持披露不收紧，返回提醒 note。"""
    audit = {"failed": [{"index": 0, "finding": "营收", "unresolved": []}]}
    dec, note = gate_block_decision(audit, "PASS", 0.5, fp_threshold=0.1)
    assert dec == "PASS"
    assert note is not None and "误报率" in note


def test_gate_block_decision_low_fp_tightens_to_replan():
    """误报率低 + gate 判 failed + 原 PASS → 收紧到 REPLAN。"""
    audit = {"failed": [{"index": 0, "finding": "营收", "unresolved": []},
                        {"index": 1, "finding": "利润", "unresolved": []}]}
    dec, note = gate_block_decision(audit, "PASS", 0.05, fp_threshold=0.1)
    assert dec == "REPLAN"
    assert note is not None and "收紧" in note


def test_gate_block_decision_never_relaxes_fail():
    """传入 FAIL → 从不放松（即使误报率低也保持 FAIL）。"""
    audit = {"failed": [{"index": 0, "finding": "营收", "unresolved": []}]}
    dec, _ = gate_block_decision(audit, "FAIL", 0.0, fp_threshold=0.1)
    assert dec == "FAIL"


def test_gate_block_decision_no_failed_returns_base():
    """gate 未判 failed → 不收紧，返回原决策。"""
    dec, note = gate_block_decision({"failed": []}, "PASS", 0.0, fp_threshold=0.1)
    assert dec == "PASS"
    assert note is None
