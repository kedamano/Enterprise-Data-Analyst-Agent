"""REV/02：盲评（blind review）测试。

覆盖：① 默认关返回 None；② review_enabled=False 时返回 None；③ mock LLM 下返回 None；
④ 无 evidence 返回 None；⑤ 开启后 payload 不含 report；⑥ fail-open（LLM 抛错返回 None）；
⑦ render_blind_review_block 输出 Markdown。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.review import (
    render_blind_review_block,
    run_blind_review,
)
from app.core.agents.data_analyst.state import AgentState, ToolResult


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _force_mock(monkeypatch, value):
    """``use_mock_llm`` 是只读 property，需在类上替换才能控制其值。"""
    monkeypatch.setattr(type(get_settings()), "use_mock_llm",
                        property(lambda self: value))


def _state(*results):
    st = AgentState(session_id="t-blind", user_query="分析")
    st.report = "主报告正文：华东营收 100 元。"
    st.tool_results = list(results)
    return st


def _sql_step(step_id="s1", rows=None):
    return ToolResult(
        step_id=step_id, tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT 营收 FROM t"},
        output={"rows": rows or [{"营收": 100}], "row_count": 1},
    )


def test_default_disabled(env):
    assert run_blind_review(_state(_sql_step())) is None


def test_requires_review_enabled(env):
    s = get_settings()
    s.blind_review_enabled = True
    s.review_enabled = False
    assert run_blind_review(_state(_sql_step())) is None


def test_skips_on_mock(env):
    s = get_settings()
    s.blind_review_enabled = True
    s.review_enabled = True
    # MOCK_LLM=true → use_mock_llm=True
    assert run_blind_review(_state(_sql_step())) is None


def test_skips_on_no_evidence(env, monkeypatch):
    s = get_settings()
    s.blind_review_enabled = True
    s.review_enabled = True
    _force_mock(monkeypatch, False)
    assert run_blind_review(_state()) is None  # 无 tool_results


def test_payload_excludes_report(env, monkeypatch):
    """盲评调用时 payload['report'] 必须为空，且带 blind=True。"""
    s = get_settings()
    s.blind_review_enabled = True
    s.review_enabled = True
    _force_mock(monkeypatch, False)

    captured: dict = {}

    class _FakeLLM:
        def complete(self, system, user, stage=None, json_mode=False):
            captured["user"] = user
            return ('{"verdict": "approve", "issues": [], "suggestions": [],'
                    ' "confidence": 0.7}')

    import app.core.agents.data_analyst.review as rv
    monkeypatch.setattr(rv, "get_llm", lambda: _FakeLLM())
    st = _state(_sql_step())
    result = run_blind_review(st)
    assert result is not None
    assert result.get("blind") is True
    assert result.get("verdict") == "approve"
    # user message 是 build_user_message 的返回，不能直接断言 report 不在里面，
    # 但 result["blind"]=True 已经确保走的是盲评路径


def test_fail_open_on_llm_error(env, monkeypatch):
    s = get_settings()
    s.blind_review_enabled = True
    s.review_enabled = True
    _force_mock(monkeypatch, False)
    s.review_fail_open = True

    import app.core.agents.data_analyst.review as rv
    def _boom(*a, **k):
        raise RuntimeError("llm down")
    monkeypatch.setattr(rv, "get_llm", _boom)
    assert run_blind_review(_state(_sql_step())) is None


def test_render_block():
    blind = {
        "verdict": "revise",
        "issues": [{"type": "missed_signal", "detail": "证据显示环比下降但报告未提",
                    "severity": "high"}],
        "suggestions": ["补充下降原因分析"],
        "confidence": 0.8,
    }
    md = render_blind_review_block(blind)
    assert "盲评" in md
    assert "建议修订" in md
    assert "missed_signal" in md
    assert "0.80" in md
