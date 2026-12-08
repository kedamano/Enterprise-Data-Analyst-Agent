"""CTX/01：手写 handoff note（结构化交接摘要）测试。

覆盖：① 五段齐全的正常 state；② 缺 analysis/reflection 时不硬凑（诚实留空）；
③ render 空段跳过 / 全空返回空串；④ note 不清空任何 state 字段（非破坏性）；
⑤ 下一步优先吃 reflection.replan_objectives + missing_evidence。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.core.agents.data_analyst.handoff import (
    build_handoff_note,
    render_handoff_block,
)
from app.core.agents.data_analyst.state import (
    AnalysisResult,
    AgentState,
    PlanModel,
    ReflectionResult,
    ToolResult,
)


def _full_state():
    st = AgentState(session_id="t-handoff", user_query="分析华东营收")
    st.plan = PlanModel(goal="回答华东营收趋势", risk_points=["样本量小"])
    st.tool_results = [
        ToolResult(step_id="s1", tool="schema_search", status="SUCCESS"),
        ToolResult(step_id="s2", tool="sql_query", status="SUCCESS"),
        ToolResult(step_id="s3", tool="viz_tool", status="FAILED", error="boom"),
    ]
    st.analysis = AnalysisResult(findings=[
        {"finding": "华东 Q3 环比下降 8%"},
    ])
    st.reflection = ReflectionResult(
        decision="REPLAN",
        replan_objectives=["补同比口径"],
        missing_evidence=["缺 2025 同比数据"],
    )
    st.replan_count = 1
    return st


def test_builds_all_five_sections():
    note = build_handoff_note(_full_state())
    secs = note["sections"]
    assert "目标" in secs and secs["目标"] == "回答华东营收趋势"
    assert "已做" in secs and "s1:schema_search" in secs["已做"]
    assert "发现" in secs and "环比下降" in secs["发现"]
    assert "下一步" in secs and "补同比口径" in secs["下一步"]
    assert "风险" in secs
    # markdown 渲染含标题
    assert "Handoff Note" in note["markdown"]
    assert note["replan_round"] == 1


def test_failed_tool_not_counted_as_done():
    st = _full_state()
    note = build_handoff_note(st)
    assert "viz_tool" not in note["sections"]["已做"], "失败步骤不应算'已做'"


def test_missing_evidence_goes_to_next_steps():
    st = _full_state()
    note = build_handoff_note(st)
    assert "缺 2025 同比数据" in note["sections"]["下一步"]


def test_bare_state_does_not_fabricate():
    """空 state：各段诚实留空，markdown 仍可渲染（至少有目标回退 user_query）。"""
    st = AgentState(session_id="t", user_query="随便问问")
    note = build_handoff_note(st)
    assert note["sections"]["目标"] == "随便问问"  # plan.goal 空 → 回退 user_query
    assert note["sections"]["已做"] == ""
    assert note["sections"]["发现"] == ""


def test_risk_falls_back_to_plan():
    st = _full_state()
    # reflection.raw 没有 risk_points，风险应回退到 plan.risk_points
    note = build_handoff_note(st)
    assert "样本量小" in note["sections"]["风险"]


def test_render_skips_empty_sections():
    md = render_handoff_block({"目标": "做 X", "已做": "", "发现": "", "下一步": "", "风险": ""})
    assert "目标" in md and "做 X" in md
    assert "已做" not in md  # 空段跳过


def test_render_all_empty_returns_empty_string():
    assert render_handoff_block({}) == ""
    assert render_handoff_block({"目标": "", "已做": "  "}) == ""


def test_note_is_non_destructive():
    """build_handoff_note 绝不修改/清空 state 字段（纯读）。"""
    st = _full_state()
    before = st.model_dump()
    build_handoff_note(st)
    after = st.model_dump()
    assert before == after, "handoff note 生成不得改动 state"
