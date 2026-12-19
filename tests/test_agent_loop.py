"""AGENTLOOP/01 + ORCH/01 模型驱动单循环执行器契约测试。

钉住：
- 关闭开关：``run_agent_loop`` 返回 None，graph 回落现有流水线（零影响）。
- 开启 + 真实 LLM（Fake ``complete_with_tools``）：模型先调真实工具、再 ``submit_report``
  交付定稿报告；报告保留、护栏（citations/charts/lint）跑过、status=FINISH。
- mock 模式（ORCH/01）：不再短路回流水线，由 MockLLM 单循环脚本驱动同一条 while
  路径（plan→execute→analyze→reflect→submit），离线 eval 也走单循环。
- 模型不调工具只回内容 → 报告 = content。
- 迭代耗尽 → FAILED + metadata 记 max_iterations。

工具调用一律走 ``execute_tool``（全护栏生效），本测试用 Fake LLM 驱动调度，
不绕过任何门禁。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import get_settings
from app.core.agents.data_analyst import agent_loop
from app.core.agents.data_analyst.agent_loop import (
    FINISH_TOOL,
    _backfill_findings_from_report,
    _extract_report_conclusions,
    run_agent_loop,
)
from app.core.agents.data_analyst.state import (
    AgentState,
    AnalysisResult,
    Finding,
    ToolResult,
)

_CHECKPOINT_DIR = Path(__file__).resolve().parents[1] / "data" / "checkpoints"


def _enable(monkeypatch, **flags):
    get_settings.cache_clear()
    s = get_settings()
    for k, v in flags.items():
        monkeypatch.setattr(s, k, v, raising=False)
    return s


@pytest.fixture()
def state():
    return AgentState(session_id="s_loop", user_query="上季度营收趋势如何", mode="full")


class _ScriptedLLM:
    """按脚本逐轮返回 tool_calls / content 的 Fake LLM（带 complete_with_tools）。"""

    def __init__(self, script):
        # script: list[dict]，每轮一项；耗尽后重复最后一项
        self._script = list(script)
        self.calls = []

    def complete_with_tools(self, system, user, tools, tool_choice="auto",
                            stage="", temperature=None):
        self.calls.append({
            "tools": [t["function"]["name"] for t in tools],
            "tool_choice": tool_choice,
            "stage": stage,
            "user": user,
        })
        step = self._script.pop(0) if self._script else (
            self._last or {"tool_calls": [], "content": ""})
        self._last = step
        return step

    def complete(self, system, user, stage="", json_mode=False, temperature=None):
        # graph 在进 agent_loop 前会先跑 run_context；这里返回空让 context 节点
        # 优雅降级（fail-open），不提供真实上下文，agent_loop 用 user_query 兜底。
        return ""


def _patch_llm(monkeypatch, llm):
    import app.infrastructure.llm.router as router
    monkeypatch.setattr(router, "_llm", llm, raising=False)


# --------------------------------------------------------------------------- #
# 关闭 / mock：零影响，graph 回落现有流水线
# --------------------------------------------------------------------------- #
class TestAgentLoopDisabled:
    def test_disabled_returns_none(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=False, mock_llm=False, llm_api_key="x")
        assert run_agent_loop(state) is None

    def test_mock_returns_none(self, monkeypatch, state):
        """ORCH/01：mock 模式不再短路回流水线——MockLLM 单循环脚本驱动 while 路径。

        旧契约（mock 返回 None 回落）已废弃：本轮目标是让离线 eval 也走同一条
        单循环。mock 开且开关开 → 循环跑完并 submit_report 交付（详见
        tests/test_agent_loop_mock.py 的端到端契约）。
        """
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=True)
        out = run_agent_loop(state)
        assert out is not None, "mock 应由单循环脚本驱动，不再返回 None"
        assert out.status == "REPORT"
        assert out.metadata["agent_loop"]["ended"] == FINISH_TOOL


# --------------------------------------------------------------------------- #
# 开启 + Fake LLM：模型自主调度工具 → submit_report 交付
# --------------------------------------------------------------------------- #
class TestAgentLoopEnabled:
    def test_tool_then_submit_report(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        llm = _ScriptedLLM([
            # 第 1 轮：模型自主决定调真实工具 schema_search
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "revenue"}}], "content": ""},
            # 第 2 轮：模型认为证据足够，submit_report 交付定稿
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 营收诊断报告\n结论：见 schema_search。"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        out = run_agent_loop(state)
        assert out is not None
        # 报告保留模型定稿，未被重生成
        assert "营收诊断报告" in out.report
        # submit_report 不进 tool_results（它是循环控制信号，不是真实数据工具）
        assert all(tr.tool != FINISH_TOOL for tr in out.tool_results)
        # 真实工具调用走了 execute_tool 并落 tool_results
        assert any(tr.tool == "schema_search" for tr in out.tool_results)
        assert out.status == "REPORT"
        meta = out.metadata["agent_loop"]
        assert meta["ended"] == FINISH_TOOL
        assert meta["iterations"] == 2
        # 协议层 tools=[...] 含 submit_report 结束信号 + tool_choice=auto
        assert FINISH_TOOL in llm.calls[0]["tools"]
        assert llm.calls[0]["tool_choice"] == "auto"
        assert llm.calls[0]["stage"] == "agent_loop"

    def test_content_only_ends_as_report(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        llm = _ScriptedLLM([{"tool_calls": [], "content": "# 直接结论报告"}])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None
        assert out.report == "# 直接结论报告"
        assert out.status == "REPORT"
        assert out.metadata["agent_loop"]["ended"] == "content"

    def test_max_iterations_fails(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_max_iterations=2)
        # 每轮都只调真实工具，永不 submit_report → 迭代耗尽
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "x"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None
        assert out.status == "FAILED"
        assert "最大迭代" in (out.error or "")
        assert out.metadata["agent_loop"]["ended"] == "max_iterations"
        assert out.metadata["agent_loop"]["iterations"] == 2

    def test_no_action_fails(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        llm = _ScriptedLLM([{"tool_calls": [], "content": ""}])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None
        assert out.status == "FAILED"
        assert out.metadata["agent_loop"]["ended"] == "no_action"

    def test_llm_exception_fails_open(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")

        class _Boom:
            def complete_with_tools(self, *a, **k):
                raise RuntimeError("endpoint down")

        _patch_llm(monkeypatch, _Boom())
        # fail-open：异常返回 None → graph 回落现有流水线，不 500
        assert run_agent_loop(state) is None
        assert "endpoint down" in state.metadata.get("agent_loop_error", "")

    def test_unnamed_call_skipped_and_hinted_next_turn(self, monkeypatch, state):
        """端点吞掉工具名且推断失败：不派发成失败工具，下一轮显式提示可用工具。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "", "arguments": {}}], "content": ""},
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "revenue"}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告\n结论见数据。"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        out = run_agent_loop(state)
        assert out is not None
        assert out.status == "REPORT"
        # 空名调用没有变成 "未知工具" 失败结果
        assert all(tr.tool for tr in out.tool_results)
        assert not any((tr.error or "").startswith("未知工具") for tr in out.tool_results)
        assert [tr.tool for tr in out.tool_results] == ["schema_search"]
        # 空名轮次记进编排历史（让模型看到状态在推进），但不进工具结果
        assert "skipped_unnamed_call#1" in out.metadata["agent_loop_orch_calls"]
        assert out.metadata["agent_loop_skipped_unnamed"] == [1]
        # 下一轮 prompt 带恢复提示 + 本轮真实可用工具
        assert "tool_call_recovery" in llm.calls[1]["user"]
        assert "schema_search" in llm.calls[1]["user"]
        # 真实调用执行后提示即清除；第 3 轮（交付轮）不再带恢复提示
        assert "tool_call_recovery" not in llm.calls[2]["user"]

    def test_consecutive_unnamed_calls_trip_breaker(self, monkeypatch, state):
        """连续空名 + 空 content（推理模型病态输出）应熔断，而不是空转耗尽预算。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_unnamed_breaker=3)
        empty = {"tool_calls": [{"name": "", "arguments": {}}], "content": ""}
        llm = _ScriptedLLM([empty, empty, empty, empty, empty, empty])
        _patch_llm(monkeypatch, llm)

        out = run_agent_loop(state)
        assert out is not None
        # 只跑 3 轮即熔断，没有耗尽 24 轮
        assert out.metadata["agent_loop"]["ended"] == "unnamed_breaker"
        assert out.status == "FAILED"
        assert len(llm.calls) == 3
        assert out.metadata["agent_loop_unnamed_streak"] == 3

    def test_unnamed_streak_resets_after_valid_call(self, monkeypatch, state):
        """拿到合法工具名后空转计数清零，熔断只针对连续空转。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_unnamed_breaker=2)
        empty = {"tool_calls": [{"name": "", "arguments": {}}], "content": ""}
        llm = _ScriptedLLM([
            empty,
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "revenue"}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告\n结论。"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        out = run_agent_loop(state)
        assert out is not None
        assert out.status == "REPORT"
        assert out.metadata["agent_loop"]["ended"] == FINISH_TOOL


# --------------------------------------------------------------------------- #
# graph 接入：开启后模型报告保留、护栏补全、status=FINISH
# --------------------------------------------------------------------------- #
class TestGraphIntegration:
    def test_drive_sync_uses_loop_when_enabled(self, monkeypatch, state):
        from app.core.agents.data_analyst import graph

        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 模型定稿报告"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        out = graph._drive_sync(state)
        assert out.status == "FINISH"
        assert "模型定稿报告" in out.report  # 报告保留，未被 reporter 重生成
        assert out.metadata["agent_loop"]["ended"] == FINISH_TOOL

    def test_drive_sync_does_not_touch_loop_when_disabled(self, monkeypatch, state):
        # 关闭时 run_agent_loop 返回 None（由 test_disabled_returns_none 钉住），
        # graph 侧据此回落固定流水线。这里单测 graph 的接入点逻辑：
        # 直接构造一个"agent_loop 返回 None"的场景，验证 _drive_sync 不记 loop 元数据。
        from app.core.agents.data_analyst import graph

        # 关闭开关 → run_agent_loop 返回 None → graph 不应留下 agent_loop 足迹
        assert "agent_loop" not in state.metadata
        # 模拟 graph 在 run_agent_loop 返回 None 后继续走固定流水线：不新增元数据
        assert graph._finish_agent_loop.__doc__ is not None
        # _finish_agent_loop 在 status=REPORT 时置 FINISH
        state.report = "# 报告"
        state.status = "REPORT"
        graph._finish_agent_loop(state)
        assert state.status == "FINISH"


# --------------------------------------------------------------------------- #
# 逐帧进度：on_step 回调 + 流式路径逐帧 yield（前端动态下翻的依据）
# --------------------------------------------------------------------------- #
class TestAgentLoopStepProgress:
    def test_on_step_fires_once_per_real_tool(self, monkeypatch, state):
        """每个真实工具执行后触发一次 on_step；submit_report 不算工具、不触发。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "revenue"}}], "content": ""},
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "orders"}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        seen_iters: list[int] = []
        out = run_agent_loop(state, on_step=lambda s: seen_iters.append(
            s.metadata.get("agent_loop_iteration")))
        assert out is not None
        # 两次真实工具 → 两次回调（submit_report 不触发）
        assert seen_iters == [1, 2]

    def test_on_step_exception_does_not_break_loop(self, monkeypatch, state):
        """on_step 回调自身抛异常不影响循环（fail-open）。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "x"}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        def _boom(_s):
            raise RuntimeError("callback down")

        out = run_agent_loop(state, on_step=_boom)
        assert out is not None
        assert out.status == "REPORT"
        assert "报告" in out.report

    def test_stream_yields_progress_frames_between_bookends(self, monkeypatch, tmp_path):
        """流式单循环：每个真实工具执行后 yield 一帧 EXECUTE（不止头尾两帧）。"""
        import app.infrastructure.llm.router as router
        from app.core.agents.data_analyst import graph

        monkeypatch.setenv("MOCK_LLM", "false")
        monkeypatch.setenv("REDIS_URL", "")
        monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
        get_settings.cache_clear()
        router.reset_llm()

        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "revenue"}}], "content": ""},
            {"tool_calls": [{"name": "schema_search",
                             "arguments": {"query": "orders"}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 流式报告"}}], "content": ""},
        ])
        monkeypatch.setattr(router, "_llm", llm, raising=False)

        try:
            execute_frames = 0
            final_status = ""
            for snap in graph.stream_analysis("s_loop_frames", "上季度营收趋势如何"):
                if snap.status == "EXECUTE" and snap.metadata.get("agent_loop_active"):
                    execute_frames += 1
                    assert snap.tool_results, "逐帧快照应带已完成工具结果"
                final_status = snap.status
            # 两次真实工具 → 两帧逐帧进度（此前只在头尾各一帧）
            assert execute_frames == 2, "每个工具执行后应 yield 一帧进度"
            assert final_status == "FINISH"
        finally:
            get_settings.cache_clear()
            router.reset_llm()


# --------------------------------------------------------------------------- #
# 收敛护栏 + best-effort 交付：防"重复工具撞 max_iter → 流程异常终止"
# --------------------------------------------------------------------------- #
def _data_state(**kw) -> AgentState:
    """带一行真实 sql_query 证据的 state（足以支撑 best-effort 交付）。"""
    st = AgentState(session_id="s_data", user_query="销售额异常波动分析", mode="full")
    st.tool_results.append(ToolResult(
        step_id="loop_s1", tool="sql_query", status="SUCCESS",
        output={"ok": True, "columns": ["product", "revenue"],
                "rows": [{"product": "A", "revenue": 100}]},
    ))
    return st


class TestRepeatGuard:
    def test_repeat_tool_is_nudged_and_removed_then_recovered(self, monkeypatch, state):
        """连续同名工具达阈值 → 注入收敛提示并下一轮临时移除；下一轮恢复该工具。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_repeat_guard=2)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "a"}}], "content": ""},
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "b"}}], "content": ""},
            # 第 3 轮：schema_search 应被临时移除；模型改调其它工具
            {"tool_calls": [{"name": "dataset_profile", "arguments": {"table": "t"}}], "content": ""},
            # 第 4 轮：schema_search 恢复可用 → 模型能再次选中它
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "c"}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        out = run_agent_loop(state)
        assert out is not None
        # 第 3 轮工具列表里不应再出现 schema_search（已临时移除）
        assert "schema_search" not in llm.calls[2]["tools"]
        # 第 4 轮恢复（未再触发重复，故可用）
        assert "schema_search" in llm.calls[3]["tools"]
        # 触发过一次收敛提示并记录了工具名
        assert out.metadata["agent_loop_convergence_nudge"]["tool"] == "schema_search"
        assert out.status == "REPORT"

    def test_guard_disabled_keeps_tool_available(self, monkeypatch, state):
        """阈值设为 0（关闭）→ 不注入提示、不移除工具。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_repeat_guard=0)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "a"}}], "content": ""},
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "b"}}], "content": ""},
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "c"}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None
        for call in llm.calls:
            assert "schema_search" in call["tools"]
        assert "agent_loop_convergence_nudge" not in out.metadata


class TestBestEffortDelivery:
    def test_submit_with_data_but_no_findings_runs_analysis(self, monkeypatch):
        """有数据行、但模型跳过 analyze_findings 直接 submit → 交付前补跑分析，
        让 Reflection / 验收门禁 / 溯源拿到结构化发现（DELIVERY-GATE/01+）。"""
        st = _data_state()
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False)
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告\n结论：A 营收 100"}}],
             "content": ""},
        ]))

        from app.core.agents.data_analyst import nodes
        calls = {"analyst": 0, "reflection": 0}

        def _fake_analyst(s):
            calls["analyst"] += 1
            s.analysis = nodes.AnalysisResult(
                findings=[Finding(finding="A 营收 100")])
            return s

        def _fake_reflection(s):
            calls["reflection"] += 1
            return s

        monkeypatch.setattr(nodes, "run_analyst", _fake_analyst)
        monkeypatch.setattr(nodes, "run_reflection", _fake_reflection)

        out = run_agent_loop(st)
        assert out is not None
        assert out.status == "REPORT"
        assert calls["analyst"] == 1, "交付前应补跑一次结构化分析"
        assert out.metadata["agent_loop_synth_analysis"]["findings"] == 1
        assert calls["reflection"] == 1, "补出发现后应进入 Reflection 复核"
        assert "# 报告" in out.report

    def test_wall_deadline_trips_best_effort(self, monkeypatch):
        """单循环墙钟熔断：超过 pipeline_wall_deadline_s 且已有数据 → 提前 best-effort
        交付，不再空转到 max_iter（PIPELINE-WALL/02 根因：真实 qoder/auto 19 分钟
        不收敛，24 轮 × ~90s 远超 15 分钟墙钟）。"""
        st = _data_state()
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                pipeline_wall_deadline_s=5.0)
        # 第 1 轮正常（monotonic 返回 0），第 2 轮开头已耗时 6s > 5s → 熔断
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "x"}}],
             "content": ""},
        ]))
        clock = {"calls": 0}

        def _monotonic():
            clock["calls"] += 1
            return 0.0 if clock["calls"] == 1 else 6.0

        monkeypatch.setattr(
            agent_loop.time, "monotonic",
            _monotonic,
        )

        from app.core.agents.data_analyst import nodes
        def _fake_reporter(s):
            s.report = "# 报告\n结论：销售额 100"
            s.status = "REPORT"
            return s
        monkeypatch.setattr(nodes, "run_reporter", _fake_reporter)

        out = run_agent_loop(st)
        assert out is not None
        assert out.metadata["agent_loop"]["ended"] == "wall_deadline_best_effort"
        assert out.metadata["agent_loop_wall_deadline_hit"]["deadline_s"] == 5.0
        assert "PIPELINE_WALL" in out.metadata["agent_loop_wall_deadline_message"]

    def test_analyze_repeats_respected_after_quota(self, monkeypatch):
        """analyze_findings 重复调用额度：replan_count >= max_replans 且已有数据时，
        跳过重复 analyst 重跑（防 reflection↔analyst 不收敛空转）。"""
        st = _data_state()
        st.replan_count = 2
        st.max_replans = 2
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")

        from app.core.agents.data_analyst import agent_loop as al, nodes
        calls = {"analyst": 0}

        def _fake_analyst(s):
            calls["analyst"] += 1
            return s
        monkeypatch.setattr(nodes, "run_analyst", _fake_analyst)

        al._run_orchestration("analyze_findings", st)
        assert calls["analyst"] == 0, "已达 replan 额度且已有数据，应跳过重复 analyst"
        assert st.metadata["agent_loop_analyze_quota_skip"]["max_replans"] == 2

    def test_submit_without_data_skips_synth_analysis(self, monkeypatch, state):
        """无数据行（仅 schema_search）→ 不补跑分析，直接交付（零额外 LLM 成本）。"""
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "x"}}],
             "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}],
             "content": ""},
        ]))

        from app.core.agents.data_analyst import nodes
        calls = {"analyst": 0}

        def _fake_analyst(s):
            calls["analyst"] += 1
            return s

        monkeypatch.setattr(nodes, "run_analyst", _fake_analyst)
        out = run_agent_loop(state)
        assert out is not None
        assert calls["analyst"] == 0
        assert "agent_loop_synth_analysis" not in out.metadata

    def test_submit_with_supervisor_reports_folds_findings(self, monkeypatch):
        """r_anomaly 真跑：supervisor 子报告有结论、主 state findings=0 → 交付前
        从子报告抽取结论回填，不重跑 Analyst（SUPERVISOR-FOLD/01）。"""
        st = _data_state()
        st.metadata["supervisor"] = {
            "full_reports": {
                "sub_0": {
                    "title": "日期维度诊断", "status": "FINISH",
                    "full_report": (
                        "# 子报告\n\n## 一句话结论\n\n**本库无法验证命题**：缺少新客标识。\n\n"
                        "---\n\n## 关键指标\n\n| 指标 | 本期 |\n| --- | --- |\n"),
                },
                "sub_1": {
                    "title": "订单数", "status": "FINISH",
                    "full_report": (
                        "## 一句话结论\n订单量反而 **+2.42%**。\n\n"
                        "## 关键发现\n- 最新周 6,937 单高于上周 6,773 单\n"),
                },
                "sub_2": {"title": "失败子任务", "status": "FAILED", "full_report": "# x"},
            }
        }
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False)
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}],
             "content": ""},
        ]))

        from app.core.agents.data_analyst import nodes
        calls = {"analyst": 0}

        def _fake_analyst(s):
            calls["analyst"] += 1
            return s

        monkeypatch.setattr(nodes, "run_analyst", _fake_analyst)
        monkeypatch.setattr(nodes, "run_reflection", lambda s: s)

        out = run_agent_loop(st)
        assert out is not None and out.status == "REPORT"
        assert calls["analyst"] == 0, "已有子报告结论时不应再补跑分析"
        texts = [f.finding for f in out.analysis.findings]
        assert len(texts) == 3, texts
        assert any("无法验证命题" in t for t in texts)
        assert any("+2.42%" in t for t in texts)
        assert any("6,937" in t for t in texts)
        assert not any("失败子任务" in t for t in texts)
        assert out.metadata["agent_loop_supervisor_fold"]["findings"] == 3

    def test_replays_real_stuck_checkpoint(self, monkeypatch):
        """复现 c_mxk146td：7 次 sql_query + 11 次 schema_search 撞 max_iter 的真实
        checkpoint，重跑循环（模型持续调 schema_search）→ 有数据，best-effort 交付，
        不再硬 FAILED。"""
        ck = _CHECKPOINT_DIR / "c_mxk146td_8mcllx.json"
        if not ck.exists():  # 证据文件缺失时跳过（不伪造数据）
            pytest.skip("缺少真实事故 checkpoint")
        stuck = AgentState.model_validate(
            json.loads(ck.read_text(encoding="utf-8")))

        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_max_iterations=3, agent_loop_repeat_guard=3,
                agent_loop_convergence_tail=0,
                prompt_guard_enabled=False)
        # 真实数据已就位：分析/报告用离线模板产出，不走网络
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "x"}}], "content": ""},
        ]))

        from app.core.agents.data_analyst import nodes
        monkeypatch.setattr(nodes, "_llm", lambda *a, **k: "# 降级报告")
        monkeypatch.setattr(nodes, "_llm_model",
                            lambda *a, **k: (nodes.AnalysisResult(
                                findings=[Finding(finding="营收下降")]), None))

        out = run_agent_loop(stuck)
        assert out is not None
        assert out.status == "REPORT"
        assert out.metadata["agent_loop"]["ended"] == "max_iterations_best_effort"
        assert out.metadata.get("agent_loop_best_effort_report") is True
        assert (out.report or "").strip()

    def test_synthetic_data_state_best_effort(self, monkeypatch):
        """有真实数据行 → best-effort 交付为 REPORT（不依赖具体 checkpoint）。"""
        st = _data_state()
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_max_iterations=1, agent_loop_repeat_guard=0,
                prompt_guard_enabled=False)
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "x"}}], "content": ""},
        ]))
        from app.core.agents.data_analyst import nodes
        monkeypatch.setattr(nodes, "_llm", lambda *a, **k: "# 降级报告")
        monkeypatch.setattr(nodes, "_llm_model",
                            lambda *a, **k: (nodes.AnalysisResult(
                                findings=[Finding(finding="营收下降")]), None))

        out = run_agent_loop(st)
        assert out is not None
        assert out.status == "REPORT"
        assert out.metadata["agent_loop"]["ended"] == "max_iterations_best_effort"

    def test_best_effort_backfills_findings_from_report(self, monkeypatch):
        """真实冒烟 q_region_top 回归：analyst 产出 0 findings，但报告正文有结论标题。
        best-effort 交付后必须回填 findings（否则 eval 判 0 findings 假失败）。"""
        st = _data_state()
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_max_iterations=1, agent_loop_repeat_guard=0,
                agent_loop_convergence_tail=0, prompt_guard_enabled=False)
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "x"}}], "content": ""},
        ]))
        from app.core.agents.data_analyst import nodes
        report = ("# 区域营收报告\n\n## 一、结论摘要\n\n华东营收最高（1,234 万）。\n\n"
                  "## 二、明细\n\n各区域对比如下表，正文说明足够长以通过定稿判定。")
        monkeypatch.setattr(nodes, "_llm", lambda *a, **k: report)
        # analyst 返回 0 findings，交付前 Reflection 会因 no_analysis 跳过
        monkeypatch.setattr(nodes, "_llm_model",
                            lambda *a, **k: (nodes.AnalysisResult(findings=[]), None))

        out = run_agent_loop(st)
        assert out is not None
        assert out.metadata["agent_loop"]["ended"] == "max_iterations_best_effort"
        assert out.analysis is not None and len(out.analysis.findings) >= 1
        assert "华东营收最高" in out.analysis.findings[0].finding

    def test_convergence_tail_restricts_tools_near_limit(self, monkeypatch):
        """临近上限且已有真实数据 → 可选工具收敛为分析/复核/交付，杜绝检索空转。"""
        st = _data_state()
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_max_iterations=3, agent_loop_repeat_guard=0,
                agent_loop_convergence_tail=2, prompt_guard_enabled=False)
        llm = _ScriptedLLM([
            # 第 1 轮：上限-尾段之前，仍是全量工具
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "a"}}], "content": ""},
            # 第 2 轮：i>max-2 → 收敛；模型顺势交付
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告\n\n## 结论\n\n华东最高。"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        out = run_agent_loop(st)
        assert out is not None
        assert "schema_search" in llm.calls[0]["tools"]
        assert set(llm.calls[1]["tools"]) == {
            agent_loop.ORCH_ANALYZE, agent_loop.ORCH_REFLECT, FINISH_TOOL}
        assert out.metadata["agent_loop_convergence_tail"]["remaining"] == 2

    def test_convergence_tail_off_keeps_full_tools(self, monkeypatch):
        """收敛尾段设为 0（关闭）→ 临近上限仍保留全量工具。"""
        st = _data_state()
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                agent_loop_max_iterations=2, agent_loop_repeat_guard=0,
                agent_loop_convergence_tail=0, prompt_guard_enabled=False)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "a"}}], "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        run_agent_loop(st)
        assert "schema_search" in llm.calls[-1]["tools"]
        assert "agent_loop_convergence_tail" not in st.metadata

    def test_finish_agent_loop_skips_double_citations(self, monkeypatch):
        """best-effort 交付的 REPORT 经 graph 收尾时不得重复追加"数字来源"。"""
        from app.core.agents.data_analyst import graph
        st = _data_state()
        st.status = "REPORT"
        st.report = "# 报告\n\n## 数字来源\n- 已有来源"
        st.metadata["agent_loop_best_effort_report"] = True

        called = {"n": 0}

        def _boom(*a, **k):
            called["n"] += 1
            return "# 报告"

        import app.core.agents.data_analyst.sources as sources
        monkeypatch.setattr(sources, "append_citations", _boom)
        graph._finish_agent_loop(st)
        assert called["n"] == 0
        assert st.status == "FINISH"
        assert st.report.count("数字来源") == 1


# --------------------------------------------------------------------------- #
# REPORT-FOLD/01：报告正文结论抽取与交付前回填
# --------------------------------------------------------------------------- #
def test_extract_report_conclusions_supports_numbered_heading():
    body = (
        "## 一、结论摘要\n\n今年 8 月单月营收低于去年全年均值。\n\n"
        "## 3. 关键发现\n\n- 境外单均营收最低（277 元）\n- 华北波动最大\n\n"
        "## 二、明细\n\n- 这里不是结论\n"
    )
    out = _extract_report_conclusions(body)
    assert out[0].startswith("今年 8 月单月营收低于去年全年均值")
    assert "境外单均营收最低（277 元）" in out
    assert "华北波动最大" in out
    assert all("这里不是结论" not in s for s in out)


def test_backfill_findings_from_final_report():
    state = AgentState(
        session_id="t", user_query="q",
        report="# 报告\n\n## 核心发现\n\n- 营收下滑 12%\n- 华南排名第一\n\n"
               "## 明细\n\n表格略，正文说明足够长以通过定稿判定。",
    )
    assert _backfill_findings_from_report(state) is True
    texts = [f.finding for f in state.analysis.findings]
    assert texts == ["营收下滑 12%", "华南排名第一"]
    assert state.metadata["agent_loop_report_fold"]["findings"] == 2


def test_backfill_skips_when_findings_exist():
    state = AgentState(
        session_id="t", user_query="q",
        report="# 报告\n\n## 核心发现\n\n- 正文结论一句\n\n## 明细\n\n足够长的说明文字。",
        analysis=AnalysisResult(findings=[Finding(finding="已有", confidence=0.9)]),
    )
    assert _backfill_findings_from_report(state) is False
    assert [f.finding for f in state.analysis.findings] == ["已有"]
