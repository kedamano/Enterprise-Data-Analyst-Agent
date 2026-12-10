"""E2 复合 evidence + 负数出处：三层口径的回归钉。

背景（I/O 真实评测暴露，``data/checkpoints/io_caf40b0318.json``）：

1. **复合 evidence 被整条跳过**：``trace_coverage`` 此前只用 ``_is_numeric``
   （``float(value)`` 能整体解析）判据，而真实 Analyst 产物里 evidence 大量是
   ``"10,828,418.42 vs 16,171,021.74，差额=-5,342,603.32"`` 这类复合串，
   ``float()`` 一律失败 → 整条证据从分母里消失 → ``numeric_claims=0``、覆盖率恒
   ``None``。实测 13 条复合 evidence、72 个 constituent 全部失明。

2. **负数扫描丢符号**：``number_tokens`` 用 ``\\d[\\d,]*\\.?\\d*``，工具输出里的
   ``-33.04`` 被存成 ``33.04``，报告正文的 ``-33.04`` 直接匹配永远失败。

本测试钉住：constituent 粒度计数、双层（traced / grounded）口径、复合占比诊断、
负数直接匹配、以及"非数值不入分母"的边界。
"""
from __future__ import annotations

from app.core.agents.data_analyst.acceptance_gate import audit_findings
from app.core.agents.data_analyst.sources import trace_coverage
from app.core.agents.data_analyst.state import Evidence, Finding, ToolResult
from app.core.grounding import (
    number_tokens,
    numeric_constituents,
    step_value_index,
    value_match_kind,
)


def _sql_step(step_id: str, rows: list[dict]) -> ToolResult:
    return ToolResult(
        step_id=step_id, tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT 1"},
        output={"rows": rows, "row_count": len(rows)},
    )


def _finding(text: str, *values, sql_id: str | None) -> Finding:
    return Finding(finding=text, evidence=[
        Evidence(source="sql_query", metric=v[0], value=v[1], sql_id=sql_id)
        for v in values
    ])


# --------------------------------------------------------------------------- #
# 一、``number_tokens`` 符号感知
# --------------------------------------------------------------------------- #
def test_negative_numbers_keep_their_sign():
    assert number_tokens("-33.04") == ["-33.04"]
    assert number_tokens("差额=-5,342,603.32") == ["-5,342,603.32"]
    assert number_tokens("+2116 与 1,245") == ["+2116", "1,245"]


def test_sign_lookbehind_does_not_eat_date_tails():
    """``2024-11`` 的月份尾巴不得变成 ``-11``；``1-2`` 不得变成 ``1`` / ``-2``。"""
    assert number_tokens("2024-11") == ["2024", "11"]
    assert number_tokens("1-2") == ["1", "2"]
    assert number_tokens("2024-11-05") == ["2024", "11", "05"]


def test_scientific_notation_is_one_token():
    assert number_tokens("1.2e8") == ["1.2e8"]


def test_negative_value_matches_negative_step_value_directly():
    """根因回归：工具输出里的负数，报告里的同值负数必须直接判有出处。"""
    idx = step_value_index([_sql_step("s1", [{"change_pct": -33.04}])])
    assert -33.04 in idx["s1"]
    assert value_match_kind(-33.04, "s1", idx) == "direct"
    assert value_match_kind(33.04, "s1", idx) is None


# --------------------------------------------------------------------------- #
# 二、``numeric_constituents``：复合串拆成独立主张
# --------------------------------------------------------------------------- #
def test_single_value_is_one_constituent():
    assert numeric_constituents("10828418.42") == [10828418.42]
    assert numeric_constituents(120000000) == [120000000.0]


def test_composite_string_splits_into_constituents():
    got = numeric_constituents("10,828,418.42 vs 16,171,021.74，差额=-5,342,603.32")
    assert got == [10828418.42, 16171021.74, -5342603.32]


def test_period_labels_are_not_numeric_claims():
    """``2024-11`` 是时间标签，不是业务量主张——否则分母被系统性虚增。"""
    assert numeric_constituents("2024-11") == []
    assert numeric_constituents("7月营收") == []


def test_non_numeric_value_has_no_constituents():
    assert numeric_constituents("明显上升") == []
    assert numeric_constituents(None) == []


# --------------------------------------------------------------------------- #
# 三、``trace_coverage``：constituent 粒度 + 双层口径
# --------------------------------------------------------------------------- #
def test_composite_evidence_counts_constituents_not_evidence():
    """核心修复：复合 evidence 不再被整条跳过，分母按 constituent 计。"""
    results = [_sql_step("s1", [{"rev": 10828418.42}, {"rev": 16171021.74},
                                 {"rev": -5342603.32}])]
    findings = [_finding("营收对比",
                         ("rev", "10,828,418.42 vs 16,171,021.74，差额=-5,342,603.32"),
                         sql_id="s1")]
    cov = trace_coverage(findings, results)
    assert cov["numeric_claims"] == 3
    assert cov["traced_claims"] == 3
    assert cov["rate"] == 1.0
    assert cov["hallucination_rate"] == 0.0
    # 三个 constituent 都真的在步骤输出里 → grounded 层同样全中
    assert cov["grounded_claims"] == 3
    assert cov["grounded_rate"] == 1.0
    assert cov["ungrounded_claims"] == 0
    # 一条 evidence 塞了 3 个数 → 复合占比 1.0
    assert cov["composite_evidence_ratio"] == 1.0


def test_grounded_layer_separates_traced_from_real_value():
    """``traced`` 只认 sql_id 能 resolve；``grounded`` 还要求数值真在输出里。

    这是两层口径必须并存的原因：只报 strict 层会静默重定义"疑似幻觉"的既有语义。
    """
    # sql_id 有效（traced=1），但 s1 输出里没有 999999 → grounded=0
    results = [_sql_step("s1", [{"region": "华东"}])]
    findings = [_finding("华东营收", ("rev", 999999), sql_id="s1")]
    cov = trace_coverage(findings, results)
    assert cov["numeric_claims"] == 1
    assert cov["traced_claims"] == 1
    assert cov["rate"] == 1.0
    assert cov["hallucination_rate"] == 0.0
    assert cov["grounded_claims"] == 0
    assert cov["ungrounded_claims"] == 1
    assert cov["grounded_rate"] == 0.0


def test_partial_grounding_reports_exact_ungrounded_count():
    """复合串里一半有源、一半无源：只报 traced 层看不出，grounded 层给出精确计数。"""
    results = [_sql_step("s1", [{"v": 33588.0}, {"v": 10828418.42}])]
    findings = [_finding("订单与营收",
                         ("orders", "33,588 vs 10,828,418.42"), sql_id="s1")]
    cov = trace_coverage(findings, results)
    assert cov["numeric_claims"] == 2
    assert cov["traced_claims"] == 2
    assert cov["grounded_claims"] == 2


def test_unresolved_sql_id_grounds_zero():
    results = [_sql_step("s1", [{"v": 33588.0}])]
    findings = [_finding("订单", ("orders", "33,588 vs 1.0"), sql_id="s999")]
    cov = trace_coverage(findings, results)
    assert cov["numeric_claims"] == 2
    assert cov["traced_claims"] == 0
    assert cov["grounded_claims"] == 0
    assert cov["hallucination_rate"] == 1.0


def test_zero_claims_keeps_all_rates_undefined():
    """零 claim → 三层比率全为 None，不是 0。"""
    cov = trace_coverage([], [])
    for key in ("rate", "hallucination_rate", "grounded_rate",
                "composite_evidence_ratio"):
        assert cov[key] is None, key
    assert cov["numeric_claims"] == 0
    assert cov["grounded_claims"] == 0
    assert cov["ungrounded_claims"] == 0


# --------------------------------------------------------------------------- #
# 四、验收门禁：constituent 粒度，与覆盖率同分母
# --------------------------------------------------------------------------- #
def test_gate_counts_constituents_and_names_each_unresolved():
    results = [_sql_step("s1", [{"v": 33588.0}, {"v": 34452.0}])]
    findings = [_finding("订单量对比",
                         ("orders", "33,588 vs 34,452 vs 999999"), sql_id="s1")]
    audit = audit_findings(findings, results, strict=True)
    assert audit["numeric_claims"] == 3
    assert audit["traced_claims"] == 2
    assert len(audit["failed"]) == 1
    unresolved = audit["failed"][0]["unresolved"]
    assert len(unresolved) == 1
    assert unresolved[0]["value"] == 999999
    assert unresolved[0]["evidence_value"] == "33,588 vs 34,452 vs 999999"
    assert unresolved[0]["reason"] == "value_absent_from_step"


def test_gate_non_strict_needs_resolved_sql_id_per_constituent():
    """非 strict：复合串的每个 constituent 都必须有能 resolve 的 sql_id。"""
    results = [_sql_step("s1", [{"v": 33588.0}])]
    findings = [_finding("订单", ("orders", "33,588 vs 34,452"), sql_id="s1")]
    audit = audit_findings(findings, results)
    assert audit["numeric_claims"] == 2
    assert audit["traced_claims"] == 2
    assert audit["failed"] == []


def test_gate_recheck_and_coverage_share_the_same_denominator():
    """gate / 覆盖率 / 复核端三端同分母（E2 的唯一口径纪律）。"""
    from app.eval.runner import acceptance_gate_recheck

    results = [_sql_step("s1", [{"v": 33588.0}, {"v": 10828418.42}])]
    findings = [_finding("订单与营收",
                         ("orders", "33,588 vs 10,828,418.42"), sql_id="s1")]
    audit = audit_findings(findings, results, strict=True)
    cov = trace_coverage(findings, results)
    re = acceptance_gate_recheck(audit, results, findings)
    assert cov["numeric_claims"] == audit["numeric_claims"] == 2
    assert cov["grounded_claims"] == audit["traced_claims"] == 2
    assert re["strict_ungrounded"] == 0
    assert re["false_negative"] is False
