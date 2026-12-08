"""ACCEPT/01 +：验收门禁 → Reflection 决策联动测试。

覆盖：① 开关全关 → payload 不含 acceptance_gaps；② acceptance_gate_enabled=True
但 reflection_link=False → 不含；③ 两个开关都开 + audit 有 failed → payload 含
acceptance_gaps；④ 两个开关都开 + audit 无 failed → 不含；⑤ fail-open：metadata
无 acceptance_gate 时不抛。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.state import (
    AgentState,
    AnalysisResult,
    Evidence,
    Finding,
    ReflectionResult,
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
    get_settings().acceptance_gate_enabled = False
    get_settings().acceptance_gate_reflection_link = False
    get_settings().acceptance_gate_block_enabled = False
    get_settings().acceptance_gate_block_calibrated_fp_rate = None
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def _finding(text: str, value, sql_id: str | None) -> Finding:
    return Finding(finding=text, evidence=[Evidence(value=value, sql_id=sql_id)])


def _state_with_audit(audit: dict | None) -> AgentState:
    st = AgentState(session_id="t-link", user_query="分析")
    st.context.metrics = ["营收"]
    st.analysis = AnalysisResult(findings=[_finding("营收", 100, None)], raw={})
    if audit is not None:
        st.metadata["acceptance_gate"] = audit
    return st


def _capture_reflection_payload(monkeypatch):
    """替换 _llm_model，截获传给 build_user_message 的原始 payload dict。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    captured: dict = {}

    def _fake_llm(_schema, _stage, _msg, ok=None, fallback=None):
        # payload 在 build_user_message 里已被序列化，我们直接抓 st.reflection 的
        # 上游即可——更简单的方式是拦截 state 传入前的 payload，但那在函数内部。
        # 改用：直接调 run_reflection 前后断言 state.reflection.missing_evidence
        # 或另找方法。实际上最干净的抓法是 monkeypatch build_user_message。
        captured["called"] = True
        return ReflectionResult(raw={}), None

    orig_build = nodes_mod.build_user_message

    def _spy_build(query, payload, budget_tokens=None):
        captured["payload"] = payload
        return orig_build(query, payload, budget_tokens=budget_tokens)

    monkeypatch.setattr(nodes_mod, "_llm_model", _fake_llm)
    monkeypatch.setattr(nodes_mod, "build_user_message", _spy_build)
    return captured


def test_link_disabled_by_default(env, monkeypatch):
    """两个开关都关：payload 不含 acceptance_gaps。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    from app.core.agents.data_analyst.acceptance_gate import audit_findings

    st = _state_with_audit(
        audit_findings([_finding("营收", 100, None)], [])
    )
    captured = _capture_reflection_payload(monkeypatch)
    get_settings().acceptance_gate_enabled = False
    get_settings().acceptance_gate_reflection_link = False
    nodes_mod.run_reflection(st)
    assert "acceptance_gaps" not in captured.get("payload", {})


def test_link_requires_reflection_flag(env, monkeypatch):
    """acceptance_gate_enabled=True 但 reflection_link=False：不注入。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    from app.core.agents.data_analyst.acceptance_gate import audit_findings

    st = _state_with_audit(
        audit_findings([_finding("营收", 100, None)], [])
    )
    captured = _capture_reflection_payload(monkeypatch)
    get_settings().acceptance_gate_enabled = True
    get_settings().acceptance_gate_reflection_link = False
    nodes_mod.run_reflection(st)
    assert "acceptance_gaps" not in captured.get("payload", {})


def test_link_injects_gaps_when_failed(env, monkeypatch):
    """两开关都开 + audit 有 failed：payload 含 acceptance_gaps 列表。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    from app.core.agents.data_analyst.acceptance_gate import audit_findings

    st = _state_with_audit(
        audit_findings([_finding("华东营收", 100, None)], [])
    )
    captured = _capture_reflection_payload(monkeypatch)
    get_settings().acceptance_gate_enabled = True
    get_settings().acceptance_gate_reflection_link = True
    nodes_mod.run_reflection(st)
    payload = captured.get("payload", {})
    assert "acceptance_gaps" in payload
    gaps = payload["acceptance_gaps"]
    assert isinstance(gaps, list) and len(gaps) >= 1
    assert "验收门禁" in gaps[0]


def test_link_no_injection_when_all_passed(env, monkeypatch):
    """两开关都开 + audit 无 failed：payload 不含 acceptance_gaps。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    from app.core.agents.data_analyst.acceptance_gate import audit_findings
    from app.core.agents.data_analyst.state import ToolResult

    # 全部溯源成功的 audit
    tr = ToolResult(
        step_id="s1", tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT 1"}, output={"rows": [{"营收": 100}], "row_count": 1},
    )
    audit = audit_findings([_finding("营收", 100, "s1")], [tr])
    assert audit["failed"] == []
    st = _state_with_audit(audit)
    captured = _capture_reflection_payload(monkeypatch)
    get_settings().acceptance_gate_enabled = True
    get_settings().acceptance_gate_reflection_link = True
    nodes_mod.run_reflection(st)
    assert "acceptance_gaps" not in captured.get("payload", {})


def test_link_fail_open_no_metadata(env, monkeypatch):
    """fail-open：metadata 无 acceptance_gate 时 reflection 正常完成，不抛异常。"""
    import app.core.agents.data_analyst.nodes as nodes_mod

    st = AgentState(session_id="t-link-noaudit", user_query="分析")
    st.context.metrics = ["营收"]
    st.analysis = AnalysisResult(findings=[], raw={})
    # metadata 里没有任何 acceptance_gate 键
    captured = _capture_reflection_payload(monkeypatch)
    get_settings().acceptance_gate_enabled = True
    get_settings().acceptance_gate_reflection_link = True
    nodes_mod.run_reflection(st)
    assert "acceptance_gate_link_error" not in st.metadata
    assert "acceptance_gaps" not in captured.get("payload", {})
    # reflection 仍正常写入 state
    assert st.reflection is not None


def _pass_state_with_failed_audit(env, monkeypatch):
    """构造 reflection 初判 PASS + audit 有 failed（悬空 sql_id）的 state。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    from app.core.agents.data_analyst.acceptance_gate import audit_findings
    from app.core.agents.data_analyst.state import ReflectionDecision

    st = _state_with_audit(
        audit_findings([_finding("华东营收", 999, "step_missing")], [])
    )
    st.reflection = ReflectionResult(decision=ReflectionDecision.PASS)
    # 用 monkeypatch 替换 _llm_model（**不能直接赋值模块属性**，否则测试结束后
    # 不恢复会污染后续测试——曾导致 e4/e5 单跑全绿、合跑报 AttributeError）。
    monkeypatch.setattr(nodes_mod, "_llm_model",
                        lambda *a, **k: (ReflectionResult(
                            decision=ReflectionDecision.PASS), None))
    return st


def test_block_none_calibrated_keeps_pass(env, monkeypatch):
    """未校准（calibrated_fp_rate=None）→ 不收紧，保持 PASS（GATE-BLOCK/01 保守）。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    from app.core.agents.data_analyst.state import ReflectionDecision

    st = _pass_state_with_failed_audit(env, monkeypatch)
    get_settings().acceptance_gate_enabled = True
    get_settings().acceptance_gate_block_enabled = True
    get_settings().acceptance_gate_block_calibrated_fp_rate = None
    nodes_mod.run_reflection(st)
    assert st.reflection.decision == ReflectionDecision.PASS
    assert st.metadata["acceptance_gate_block"]["tightened"] is False


def test_block_calibrated_prior_tightens_to_replan(env, monkeypatch):
    """离线校准先验误报率低（0.05 ≤ 阈值 0.1）+ audit 有 failed + 初判 PASS
    → 收紧到 REPLAN。这是打通 fp_rate 死链后的关键路径。"""
    import app.core.agents.data_analyst.nodes as nodes_mod
    from app.core.agents.data_analyst.state import ReflectionDecision

    st = _pass_state_with_failed_audit(env, monkeypatch)
    get_settings().acceptance_gate_enabled = True
    get_settings().acceptance_gate_block_enabled = True
    get_settings().acceptance_gate_block_calibrated_fp_rate = 0.05
    get_settings().acceptance_gate_block_fp_threshold = 0.1
    nodes_mod.run_reflection(st)
    assert st.reflection.decision == ReflectionDecision.REPLAN
    assert st.metadata["acceptance_gate_block"]["tightened"] is True
    # 收紧 note 进了 quality_notes，运营可读
    assert any("收紧" in n for n in (st.analysis.quality_notes or []))
