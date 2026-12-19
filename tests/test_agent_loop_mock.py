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
    def test_mock_analyst_reads_evidence_digest_payload(self):
        """证据 payload 改名 evidence_digest 后，Mock analyst 仍须看到真实证据。

        断在哪：Reflection/Analyst 的 payload 从全量 tool_results 改成压缩摘要
        （evidence_digest），Mock analyst 只认 ``tool_results`` 键，于是永远回报
        「未获取到事实数据」→ Mock reflection 判 REPLAN → 单循环空转到迭代耗尽。
        """
        import json

        from app.infrastructure.llm.router import MockLLM

        payload = {
            "evidence_digest": [
                {"step_id": "step_3", "tool": "sql_query", "status": "SUCCESS",
                 "row_count": 2, "columns": ["region", "revenue"],
                 "sample": [{"region": "华东", "revenue": 1200},
                            {"region": "华南", "revenue": 900}]},
                {"step_id": "step_4", "tool": "sql_query", "status": "FAILED",
                 "error": "column not found"},
            ],
        }
        out = MockLLM()._stage_analyst(json.dumps(payload))
        assert out["findings"], "摘要里有 SUCCESS 步骤时应产出 findings"
        assert "未获取到" not in out["findings"][0]["finding"]

    def test_mock_analyst_ignores_failed_digest_steps(self):
        """摘要里只有失败步骤 → 仍应如实回报无事实数据（不伪造证据）。"""
        import json

        from app.infrastructure.llm.router import MockLLM

        payload = {"evidence_digest": [
            {"step_id": "step_1", "tool": "sql_query", "status": "FAILED",
             "error": "syntax error"},
        ]}
        out = MockLLM()._stage_analyst(json.dumps(payload))
        assert "未获取到" in out["findings"][0]["finding"]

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

    def test_replan_round_resets_stale_reflection(self, monkeypatch, state):
        """REPLAN 被退回并重新规划后，过期的 REPLAN 结论不得拦住交付。

        断在哪：交付前门禁读到 REPLAN → 退回循环 → Mock 脚本再次 make_plan；
        若不重置反思轨迹，交付门禁每轮都读到同一份旧 REPLAN，循环直到迭代耗尽。
        语义对齐旧流水线 replan：重规划 = 新一轮，反思待重新评估。
        """
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True,
                agent_loop_max_iterations=12)

        from app.core.agents.data_analyst.agent_loop import (
            _delivery_reflection_gate, _run_orchestration,
        )
        from app.core.agents.data_analyst.state import ReflectionDecision

        _run_orchestration("make_plan", state)
        _run_orchestration("execute_plan", state)
        _run_orchestration("analyze_findings", state)
        assert state.analysis is not None
        _run_orchestration("reflect_quality", state)
        assert state.reflection is not None
        # 模拟一次 REPLAN 后回到循环：replan 额度仍有剩余
        state.reflection.decision = ReflectionDecision.REPLAN
        state.replan_count = 0
        state.max_replans = 2
        state.metadata["agent_loop_orch_calls"] = [
            "make_plan", "execute_plan", "analyze_findings", "reflect_quality"]
        _run_orchestration("make_plan", state)
        assert state.reflection is None, "重新规划后应清掉过期反思结论"
        assert "reflect_quality" not in (state.metadata.get("agent_loop_orch_calls") or [])
        # 新的反思（看到证据）应能放行交付，而不是读到旧 REPLAN
        assert _delivery_reflection_gate(state) == "proceed"


class TestLoopDisabledStillFalls:
    def test_disabled_mock_returns_none(self, monkeypatch, state):
        """关掉 agent_loop_enabled 时，mock 模式也返回 None（回落流水线）。"""
        _enable(monkeypatch, agent_loop_enabled=False, mock_llm=True)
        assert run_agent_loop(state) is None
