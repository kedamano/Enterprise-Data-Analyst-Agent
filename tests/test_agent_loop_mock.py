"""ORCH/01 契约测试：MockLLM 驱动的单循环（离线 eval 也走 while 路径）。

钉住：
- mock 模式下 ``run_agent_loop`` 不再短路回流水线，靠 MockLLM 单循环脚本驱动。
- 编排工具（make_plan/execute_plan/analyze_findings/reflect_quality）分派到 node
  函数，复用全部护栏（plan/analysis/reflection 都被填充）。
- ``submit_report`` 交付 report_tool 模板产出的 Markdown（与旧流水线 Mock reporter 同源）。
- 协议层 ``tools=[...]`` 含编排工具 + submit_report。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.agent_loop import (
    FINISH_TOOL,
    ORCHESTRATION_TOOLS,
    run_agent_loop,
)
from app.core.agents.data_analyst.state import AgentState


def _enable(monkeypatch, **flags):
    get_settings.cache_clear()
    s = get_settings()
    for k, v in flags.items():
        monkeypatch.setattr(s, k, v, raising=False)
    return s


@pytest.fixture()
def state():
    return AgentState(session_id="s_loop_mock", user_query="上季度营收趋势如何",
                      mode="full")


class TestOrchestrationTools:
    def test_orchestration_tools_exposed_in_protocol_layer(self, monkeypatch, state):
        """协议层 tools=[...] 必须含全部编排工具 + submit_report 结束信号。"""
        from app.core.agents.data_analyst.agent_loop import _openai_tools

        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True)
        tools = _openai_tools(["schema_search"])
        names = [t["function"]["name"] for t in tools]
        for orch in ORCHESTRATION_TOOLS:
            assert orch in names, f"编排工具 {orch} 应进协议层"
        assert FINISH_TOOL in names

    def test_orchestration_dispatch_fills_plan(self, monkeypatch, state):
        """make_plan 编排工具分派到 run_planner，state.plan 被填充。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True)
        # plan 默认是空 PlanModel（非 None）；make_plan 后应有真实步骤
        assert not state.plan.steps

        from app.core.agents.data_analyst.agent_loop import _run_orchestration
        _run_orchestration("make_plan", state)
        assert state.plan is not None
        assert state.plan.steps, "make_plan 后计划应有步骤"
        assert state.status == "PLAN"

    def test_orchestration_execute_fills_tool_results(self, monkeypatch, state):
        """execute_plan 编排工具分派到 run_executor_all，产出 tool_results。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True)

        from app.core.agents.data_analyst.agent_loop import _run_orchestration
        _run_orchestration("make_plan", state)
        _run_orchestration("execute_plan", state)
        assert state.tool_results, "执行计划后应有工具结果"
        assert state.status == "ANALYZE"

    def test_orchestration_analyze_and_reflect(self, monkeypatch, state):
        """analyze_findings + reflect_quality 填充 analysis 和 reflection。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True)

        from app.core.agents.data_analyst.agent_loop import _run_orchestration
        _run_orchestration("make_plan", state)
        _run_orchestration("execute_plan", state)
        _run_orchestration("analyze_findings", state)
        assert state.analysis is not None
        _run_orchestration("reflect_quality", state)
        assert state.reflection is not None
        # MockLLM 反思在有证据时判 PASS
        assert state.reflection.decision.value == "PASS"


class TestMockDrivenLoop:
    def test_mock_drives_single_loop_end_to_end(self, monkeypatch, state):
        """MockLLM 单循环脚本驱动完整 while 路径：plan→execute→analyze→reflect→submit。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True,
                agent_loop_max_iterations=12)

        out = run_agent_loop(state)
        assert out is not None, "mock 模式下循环应能驱动（不再短路）"
        assert out.report, "submit_report 应交付非空报告"
        assert "# 数据分析报告" in out.report, "报告应来自 report_tool 模板"
        assert out.status == "REPORT"
        orch_calls = out.metadata.get("agent_loop_orch_calls") or []
        for orch in ("make_plan", "execute_plan", "analyze_findings", "reflect_quality"):
            assert orch in orch_calls, f"编排工具 {orch} 应被调用过"
        assert out.metadata["agent_loop"]["ended"] == FINISH_TOOL
        assert any(
            tr.tool in ("schema_search", "dataset_profile", "sql_query", "python_analysis")
            for tr in out.tool_results
        ), "执行计划应产出真实数据工具结果"

    def test_graph_drive_sync_uses_mock_loop(self, monkeypatch, state):
        """graph._drive_sync 在 mock 模式下走单循环（不再回落流水线）。"""
        from app.core.agents.data_analyst import graph

        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True,
                prompt_guard_enabled=False)
        out = graph._drive_sync(state)
        assert out.status == "FINISH"
        assert "agent_loop" in out.metadata, "graph 应走单循环路径"
        assert out.metadata["agent_loop"]["ended"] == FINISH_TOOL
        assert out.report, "应有非空报告"


class TestLoopDisabledStillFalls:
    def test_disabled_mock_returns_none(self, monkeypatch, state):
        """关掉 agent_loop_enabled 时，mock 模式也返回 None（回落流水线）。"""
        _enable(monkeypatch, agent_loop_enabled=False, mock_llm=True)
        assert run_agent_loop(state) is None
