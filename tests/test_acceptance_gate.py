"""ACCEPT/01：验收证据门禁测试。

覆盖：① 全部数值 evidence 已溯源 → passed=total、coverage=1.0；② 缺 sql_id → failed；
③ sql_id 解析不到 SUCCESS SQL → failed；④ 零数值 claim → coverage=None；⑤ 非数值
evidence 不参与验收；⑥ 披露文本生成；⑦ Analyst 出口接入（默认关 / 开启后写 metadata）。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.acceptance_gate import (
    audit_findings,
    disclosure_note,
)
from app.core.agents.data_analyst.state import (
    AgentState,
    AnalysisResult,
    Evidence,
    Finding,
    ToolResult,
)
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()
    yield
    get_settings.cache_clear()
    get_settings().acceptance_gate_enabled = False  # 恢复默认，防污染后续测试
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def _sql_step(step_id: str, rows: list[dict]):
    return ToolResult(
        step_id=step_id, tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT 营收 FROM t"},
        output={"rows": rows, "row_count": len(rows)},
    )


def _failed_sql_step(step_id: str):
    return ToolResult(step_id=step_id, tool="sql_query", status="FAILED",
                      error="no such table")


def _finding(text: str, value, sql_id: str | None) -> Finding:
    return Finding(finding=text, evidence=[Evidence(value=value, sql_id=sql_id)])


def test_all_traced(env):
    """数值 evidence 全部能 resolve 到 SUCCESS SQL → passed=total。"""
    results = [_sql_step("s1", [{"营收": 100}])]
    findings = [_finding("华东营收", 100, "s1")]
    audit = audit_findings(findings, results)
    assert audit["total"] == 1
    assert audit["passed"] == 1
    assert audit["coverage"] == 1.0
    assert audit["failed"] == []


def test_missing_sql_id_fails(env):
    findings = [_finding("营收", 100, None)]
    audit = audit_findings(findings, [])
    assert audit["passed"] == 0
    assert len(audit["failed"]) == 1
    assert audit["coverage"] == 0.0


def test_failed_sql_step_fails(env):
    """sql_id 指向 FAILED 步骤 → 视为无效溯源。"""
    results = [_failed_sql_step("s1")]
    findings = [_finding("营收", 100, "s1")]
    audit = audit_findings(findings, results)
    assert audit["passed"] == 0
    assert audit["coverage"] == 0.0


def test_zero_claims_coverage_none(env):
    """零 finding / 零数值 claim → coverage=None（未定义 ≠ 1.0）。"""
    assert audit_findings([], [])["coverage"] is None
    # 只有非数值 evidence
    findings = [_finding("定性结论", "明显上升", None)]
    audit = audit_findings(findings, [])
    assert audit["total"] == 1
    assert audit["passed"] == 1  # 非数值不参与，视为通过
    assert audit["coverage"] is None


def test_disclosure_note(env):
    """有缺口时 disclosure_note 非空；全过时返回空串。"""
    findings = [_finding("营收", 100, None)]
    audit = audit_findings(findings, [])
    note = disclosure_note(audit)
    assert "验收门禁" in note and "ACCEPT/01" in note
    ok = audit_findings([_finding("营收", 100, "s1")],
                        [_sql_step("s1", [{"营收": 100}])])
    assert disclosure_note(ok) == ""


def test_analyst_wires_metadata(env, monkeypatch):
    """Analyst 出口：开启开关后 metadata['acceptance_gate'] 写入；默认关时不写。"""
    import app.core.agents.data_analyst.nodes as nodes_mod

    def _fake_llm(_schema, _stage, _msg, ok=None, fallback=None):
        analysis = AnalysisResult(
            findings=[_finding("营收", 100, None)],
            raw={},
        )
        return analysis, None

    st = AgentState(session_id="t-acc", user_query="分析")
    st.context.metrics = ["营收"]
    st.tool_results = []
    orig = nodes_mod._llm_model
    monkeypatch.setattr(nodes_mod, "_llm_model", _fake_llm)
    try:
        # 默认关：不写 metadata
        get_settings().acceptance_gate_enabled = False
        nodes_mod.run_analyst(st)
        assert "acceptance_gate" not in st.metadata

        # 开启：写入 metadata 并写 quality_notes
        get_settings().acceptance_gate_enabled = True
        nodes_mod.run_analyst(st)
        audit = st.metadata.get("acceptance_gate")
        assert audit is not None
        assert audit["failed"] and audit["coverage"] == 0.0
        notes = st.analysis.quality_notes or []
        assert any("验收门禁" in n for n in notes)
    finally:
        nodes_mod._llm_model = orig
        get_settings.cache_clear()


# --- ACCEPT/01 strict：逐字引用门（借鉴 dsh-a-hallucination） ---

def test_strict_catches_fabricated_value_with_valid_sql_id(env):
    """FN 形态：编造数字 + 有效 sql_id（step 输出里没这数）。非 strict 会漏报判 pass，
    strict 开启后 gate 抓住它。"""
    results = [_sql_step("s1", [{"区域": "华东"}, {"区域": "华南"}])]  # 无 999999
    findings = [_finding("华东营收", 999999, "s1")]
    # 默认关：sql_id 有效即过（漏报）
    assert audit_findings(findings, results)["failed"] == []
    # strict 开：value 不在 s1 输出里 → 判 failed
    audit = audit_findings(findings, results, strict=True)
    assert audit["failed"], audit
    assert audit["coverage"] == 0.0
    assert audit["failed"][0]["unresolved"][0]["reason"] == "value_absent_from_step"


def test_strict_keeps_grounded_value_passing(env):
    """strict 不误伤：数值真出现在声称的 sql_step 输出里 → 仍判 pass。"""
    results = [_sql_step("s1", [{"营收": 1245000}])]
    findings = [_finding("华东营收", 1245000, "s1")]
    audit = audit_findings(findings, results, strict=True)
    assert audit["failed"] == []
    assert audit["coverage"] == 1.0


def test_strict_off_by_default(env):
    """strict 门默认关：不改变老数据行为（sql_id 有效即过，即便 value 不在输出里）。"""
    get_settings.cache_clear()
    assert get_settings().acceptance_gate_strict_value_grounded is False
