"""grounding 派生值识别 —— 修 gate 对合法派生结论的误报。

真实基线（real_eval_1796712712.json, q_revenue_diag）实测：Analyst 输出的
``2116``（= 35078-32962）、``1,154.8 万``（= 11548000/10000）都是合法派生，
但 strict 逐字口径判 value_absent_from_step → 误报。

修法：``value_in_step`` 加两层有界放宽——单位换算 + 同步骤减法。本测试
钉住三类合法派生判**有出处**、真编造判**无出处**，防将来又退化回逐字口径。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.core.agents.data_analyst.acceptance_gate import audit_findings
from app.core.grounding import step_value_index, value_in_step, value_match_kind


def _results(*values: float) -> list:
    """一个 SUCCESS SQL 步骤，输出里带这些数值。"""
    return [SimpleNamespace(
        step_id="step_5", tool="sql_query", status="SUCCESS",
        output={"rows": [{"v": v} for v in values]})]


def test_direct_match_unchanged():
    """逐字匹配仍然工作——不因加派生层而退化。"""
    idx = step_value_index(_results(35078.0))
    assert value_in_step(35078, "step_5", idx)
    assert value_match_kind(35078, "step_5", idx) == "direct"


def test_unit_conversion_detected():
    """11548000 / 10000 = 1154.8 万 —— 报告值 × 10000 命中步骤值。"""
    idx = step_value_index(_results(11548000.0))
    assert value_in_step(1154.8, "step_5", idx)
    assert value_match_kind(1154.8, "step_5", idx) == "unit_conversion"


def test_same_step_diff_detected():
    """35078 - 32962 = 2116 —— 同一步骤两个值的减法派生。"""
    idx = step_value_index(_results(35078.0, 32962.0))
    assert value_in_step(2116, "step_5", idx)
    assert value_match_kind(2116, "step_5", idx) == "same_step_diff"


def test_fabricated_value_still_ungrounded():
    """真编造值（随机数）必须仍然判无出处——放宽不变成无边界。"""
    idx = step_value_index(_results(35078.0, 32962.0, 11548000.0))
    assert not value_in_step(99999.7, "step_5", idx)
    assert value_match_kind(99999.7, "step_5", idx) is None


def test_cross_step_diff_not_detected():
    """跨步骤算术拼凑必须判无出处——否则任意两数相减都能算"有出处"。"""
    results = [
        SimpleNamespace(step_id="step_1", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 100.0}]}),
        SimpleNamespace(step_id="step_2", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 37.0}]}),
    ]
    idx = step_value_index(results)
    # 63 = 100 - 37，但它们不在同一步骤 → 不算
    assert not value_in_step(63, "step_1", idx)
    assert value_match_kind(63, "step_1", idx) is None


def test_acceptance_gate_uses_derived_matching():
    """端到端：gate audit 对派生值 finding 不再误报 failed。"""
    results = _results(35078.0, 32962.0)
    findings = [SimpleNamespace(
        finding="环比增长", evidence=[SimpleNamespace(
            value=2116, sql_id="step_5")])]
    audit = audit_findings(findings, results, strict=True, any_tool=True)
    assert audit["failed"] == []
    assert audit["coverage"] == 1.0


def test_large_table_skips_pairwise_diff():
    """步骤值数 > 50 时不做 pairwise 减法——防 O(n²) 慢查。"""
    # 用 0.5 间隔，确保集合里没有相邻整数对（避免 99 被 direct 命中）
    idx = step_value_index(_results(*(i * 0.5 for i in range(100))))
    # 99 = 100 - 1 这种整数对不在集合里，且超 50 不做 pairwise
    assert value_match_kind(99, "step_5", idx) is None
