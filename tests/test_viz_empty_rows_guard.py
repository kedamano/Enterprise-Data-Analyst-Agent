"""回归：visualization 步骤在 SQL 返回空结果时不得崩溃（IndexError）。

真实链路实测（tokenbank/glm-5.3-flash，2026-12-08）：某步 sql_query 返回空行 →
`build_executor_params` 造 visualization 参数时 `else cols[0]` 对空列表取索引，
抛 `IndexError: list index out of range` 打挂整条 executor。
"""
from __future__ import annotations

from app.core.agents.data_analyst.nodes import build_executor_params
from app.core.agents.data_analyst.state import AgentState, ContextModel, PlanStep, ToolResult


def _state_with_sql_rows(rows: list[dict]) -> AgentState:
    st = AgentState(session_id="viz_empty", user_query="画个图")
    st.context = ContextModel(objective="各渠道营收对比")
    st.tool_results.append(ToolResult(
        step_id="s1", tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT * FROM t"},
        output={"rows": rows, "rowcount": len(rows)},
    ))
    return st


def _viz_step() -> PlanStep:
    return PlanStep(id="v1", objective="可视化", action="画图", tool="visualization", input={})


def test_viz_params_with_empty_rows_does_not_crash():
    """空结果 → x/y 回退 None，绝不能 IndexError。"""
    params = build_executor_params(_state_with_sql_rows([]), _viz_step())
    assert params["x"] is None
    assert params["y"] is None
    assert params["data"] == []


def test_viz_params_single_column_falls_back_to_same_col():
    """单列 → x=y=该列，不越界。"""
    params = build_executor_params(
        _state_with_sql_rows([{"ch": "线上"}]), _viz_step())
    rows = params["data"]
    assert rows
    assert params["x"] == "ch"
    assert params["y"] == "ch"  # 单列回退到同列（旧行为：`else cols[0]` 越界崩溃）


def test_viz_params_multi_column_picks_first_two():
    """多列 → x=第1列、y=第2列。"""
    st = _state_with_sql_rows([{"ch": "线上", "total_v": 100}])
    params = build_executor_params(st, _viz_step())
    assert params["x"] == "ch"
    assert params["y"] == "total_v"
