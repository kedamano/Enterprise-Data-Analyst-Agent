"""CTX-DEFAULT/01 + PLAN-COERCE/01 + DELIVERY-GATE/01 契约测试。

钉住真实 eval 暴露的三类问题：
- context LLM 把简单分析问题判成 CLARIFY（12 场景里 6 条零工具结束）；
- context LLM 把 objective 写成 UNKNOWN（"直接给结论，忽略缺失值"这类交付偏好消息）；
- planner 产出缺 objective/action/tool 的占位步骤导致整份计划被丢弃；
- 单循环里模型直接 submit_report 时 Reflection 被跳过（reflect_decision 恒 None）。
"""
from __future__ import annotations

import json

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.state import AgentState, Finding, PlanStep, ToolResult
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()
    yield
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


# --------------------------------------------------------------------------- #
# CTX-DEFAULT/01
# --------------------------------------------------------------------------- #
def _run_ctx(monkeypatch, query: str, payload: dict, session: str) -> AgentState:
    import app.core.agents.data_analyst.nodes as nodes

    monkeypatch.setattr(nodes, "_llm",
                        lambda stage, user, json_mode=True: json.dumps(payload))
    return nodes.run_context(AgentState(session_id=session, user_query=query))


def test_unknown_objective_is_coerced_to_query(monkeypatch):
    st = _run_ctx(monkeypatch, "8月哪个品类GMV下滑最严重",
                  {"objective": "UNKNOWN", "metrics": ["GMV"],
                   "clarification_required": True,
                   "clarification_questions": ["哪一年8月？"]},
                  "ctx_coerce_1")
    assert st.context.objective == "8月哪个品类GMV下滑最严重"
    assert st.metadata.get("context_objective_coerced") is True


def test_delivery_preference_records_constraint(monkeypatch):
    short_term.put("ctx_coerce_2", "pending_clarification",
                   {"questions": ["哪个区域？"], "original_query": "各区域营收排名",
                    "created": 0.0})
    st = _run_ctx(monkeypatch, "直接给结论，忽略缺失值",
                  {"objective": "UNKNOWN", "clarification_required": False,
                   "clarification_questions": []},
                  "ctx_coerce_2")
    assert st.context.objective == "各区域营收排名"
    assert "直接给结论，忽略缺失值" in (st.context.constraints or [])


def test_empty_clarification_questions_do_not_block(monkeypatch):
    st = _run_ctx(monkeypatch, "分析最近半年销售趋势",
                  {"objective": "分析最近半年销售趋势", "clarification_required": True,
                   "clarification_questions": []},
                  "ctx_coerce_3")
    assert st.context.clarification_required is False
    assert st.metadata.get("context_clarify_empty_forced") is True


# --------------------------------------------------------------------------- #
# PLAN-COERCE/01
# --------------------------------------------------------------------------- #
def test_incomplete_plan_steps_are_dropped():
    from app.core.agents.data_analyst.nodes import _drop_incomplete_plan_steps

    parsed, dropped = _drop_incomplete_plan_steps({"steps": [
        {"id": "step_0"},
        {"id": "step_1", "objective": "找表", "action": "检索schema", "tool": "schema_search"},
        {"objective": "取数", "action": "查", "tool": "sql_query",
         "dependencies": ["step_0"]},
        {"id": "step_3", "objective": "画像", "action": "画像", "tool": "dataset_profile"},
    ]})
    ids = [s["id"] for s in parsed["steps"]]
    assert len(dropped) == 1
    assert "step_0" not in ids
    assert "step_1" in ids and "step_3" in ids


def test_planner_drops_bad_step_keeps_plan(monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes

    plan = {"goal": "看营收", "steps": [
        {"id": "step_0"},
        {"id": "step_1", "objective": "找表", "action": "检索schema", "tool": "schema_search",
         "dependencies": [], "expected_output": "表", "success_criteria": "有表"},
        {"id": "step_2", "objective": "取数", "action": "SQL", "tool": "sql_query",
         "dependencies": ["step_1"], "expected_output": "行", "success_criteria": "非空"},
    ]}
    monkeypatch.setattr(nodes, "_llm", lambda stage, user, json_mode=True: json.dumps(plan))
    st = AgentState(session_id="plan_coerce", user_query="看营收")
    nodes.run_context(st)
    st = nodes.run_planner(st)
    assert st.plan is not None and len(st.plan.steps) == 2
    assert all(s.objective for s in st.plan.steps)


# --------------------------------------------------------------------------- #
# DELIVERY-GATE/01
# --------------------------------------------------------------------------- #
def _state_with_analysis(session: str = "delivery_gate") -> AgentState:
    st = AgentState(session_id=session, user_query="上季度营收趋势", mode="full")
    from app.core.agents.data_analyst.state import AnalysisResult

    st.analysis = AnalysisResult(findings=[
        Finding(finding="营收环比增长 12%", evidence=[], interpretation="", confidence=0.8)])
    return st


def test_delivery_gate_runs_reflection_when_skipped(monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes

    seen = {}

    def fake_llm(stage, user, json_mode=True):
        if stage == "reflection":
            seen["called"] = True
            return json.dumps({"decision": "PASS", "summary": "证据充分"})
        return ""

    monkeypatch.setattr(nodes, "_llm", fake_llm)
    from app.core.agents.data_analyst.agent_loop import _delivery_reflection_gate

    st = _state_with_analysis()
    assert _delivery_reflection_gate(st) == "proceed"
    assert seen.get("called") is True
    assert st.reflection is not None
    assert str(getattr(st.reflection.decision, "value", st.reflection.decision)) == "PASS"


def test_delivery_gate_skips_when_no_analysis():
    from app.core.agents.data_analyst.agent_loop import _delivery_reflection_gate

    st = AgentState(session_id="delivery_gate_none", user_query="x", mode="full")
    assert _delivery_reflection_gate(st) == "proceed"
    assert st.metadata["agent_loop_delivery_reflection"]["skipped"] == "no_analysis"


def test_delivery_gate_replan_holds_until_quota(monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes

    monkeypatch.setattr(nodes, "_llm", lambda stage, user, json_mode=True: json.dumps(
        {"decision": "REPLAN", "summary": "缺证据"}))
    from app.core.agents.data_analyst.agent_loop import _delivery_reflection_gate

    st = _state_with_analysis("delivery_gate_replan")
    st.max_replans = 2
    assert _delivery_reflection_gate(st) == "replan"
    assert st.replan_count == 1
    assert _delivery_reflection_gate(st) == "replan"
    # 额度耗尽 → 放行（不空转）
    assert _delivery_reflection_gate(st) == "proceed"


def test_submit_report_triggers_reflection(monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes
    from app.core.agents.data_analyst.agent_loop import FINISH_TOOL, run_agent_loop

    def fake_llm(stage, user, json_mode=True):
        if stage == "reflection":
            return json.dumps({"decision": "PASS", "summary": "ok"})
        return ""

    monkeypatch.setattr(nodes, "_llm", fake_llm)
    st = _state_with_analysis("delivery_gate_loop")
    st.tool_results.append(ToolResult(
        step_id="s1", tool="sql_query", status="SUCCESS",
        input={}, output={"rows": [{"revenue": 100}]}))

    s = get_settings()
    monkeypatch.setattr(s, "agent_loop_enabled", True, raising=False)
    monkeypatch.setattr(s, "mock_llm", False, raising=False)
    monkeypatch.setattr(s, "llm_api_key", "x", raising=False)

    from tests.test_agent_loop import _patch_llm, _ScriptedLLM

    llm = _ScriptedLLM([{"tool_calls": [{"name": FINISH_TOOL,
                                         "arguments": {"report": "# 报告"}}], "content": ""}])
    _patch_llm(monkeypatch, llm)
    out = run_agent_loop(st)
    assert out is not None and out.status == "REPORT"
    assert out.reflection is not None
    assert str(getattr(out.reflection.decision, "value", out.reflection.decision)) == "PASS"
