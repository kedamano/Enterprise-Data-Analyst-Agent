"""Reflection/Analyst payload：长工具结果不得被上下文预算裁光证据。

真实基线（q_revenue_diag / q_region_top）实测：``run_reflection`` 把
``analysis.raw`` + 全部 ``tool_results`` 原样塞进 payload，raw 39754 token，
经 16000 预算后**只剩 context**，模型于是判 FAIL "上下文内无任何工具返回结果"。

修法：payload 里 ``analysis`` 不带 ``raw``，``tool_results`` 换成确定性证据摘要
（``evidence_digest``：每步 step_id/tool/status/row_count/columns/sample）。
本测试钉住：每个 SUCCESS 步骤仍在摘要里、``analysis.raw`` 不在、不触发裁剪。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.state import (
    AgentState,
    AnalysisResult,
    Finding,
    ReflectionResult,
    ToolResult,
)
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm

pytestmark = pytest.mark.quarantine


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
    reset_llm()
    short_term._store.clear()


def _capture_payload(monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes_mod

    captured: dict = {}
    orig_build = nodes_mod.build_user_message

    def _fake_llm(schema, _stage, msg, ok=None, fallback=None):
        # 记录真正发给模型的文本，用于断言"证据没被裁掉"
        captured["message"] = msg
        if schema is ReflectionResult:
            return ReflectionResult(), None
        return schema(findings=[Finding(finding="x")]), None

    def _spy_build(query, payload, budget_tokens=None):
        captured["payload"] = payload
        return orig_build(query, payload, budget_tokens=budget_tokens)

    monkeypatch.setattr(nodes_mod, "_llm_model", _fake_llm)
    monkeypatch.setattr(nodes_mod, "build_user_message", _spy_build)
    return captured


def _state_with_many_steps(n: int = 21) -> AgentState:
    st = AgentState(session_id="t-digest", user_query="分析营收")
    st.context.metrics = ["营收"]
    # raw 故意做大：真基线里 raw 独占 10827 token，是把证据挤掉的元凶
    st.analysis = AnalysisResult(
        findings=[Finding(finding="营收下滑")],
        raw={"huge": "x" * 40000},
    )
    st.tool_results = [
        ToolResult(
            step_id=f"loop_s{i}", tool="sql_query", status="SUCCESS",
            output={"rows": [{"month": f"2024-{i:02d}", "revenue": 1000.0 + i}],
                    "row_count": 1},
        )
        for i in range(n)
    ]
    return st


def test_reflection_digest_keeps_every_success_step(env, monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes_mod

    st = _state_with_many_steps()
    captured = _capture_payload(monkeypatch)
    nodes_mod.run_reflection(st)

    payload = captured["payload"]
    digest = payload.get("evidence_digest")
    assert isinstance(digest, list)
    ids = {d["step_id"] for d in digest}
    assert {r.step_id for r in st.tool_results} <= ids
    # analysis.raw 不再进入 prompt
    assert "raw" not in payload["analysis"]
    # 证据真的留在最终文本里（没被 context_budget 裁掉）
    assert "evidence_digest" in captured["message"]
    assert "<context_budget>" not in captured["message"]


def test_analyst_digest_keeps_every_success_step(env, monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes_mod

    st = _state_with_many_steps()
    captured = _capture_payload(monkeypatch)
    nodes_mod.run_analyst(st)

    payload = captured["payload"]
    digest = payload.get("evidence_digest")
    assert isinstance(digest, list)
    assert {r.step_id for r in st.tool_results} <= {d["step_id"] for d in digest}
    # Analyst 不接收上一轮 analysis（无 raw 泄漏面），只断言证据没被裁
    assert "<context_budget>" not in captured["message"]

