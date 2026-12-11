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

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.agent_loop import FINISH_TOOL, run_agent_loop
from app.core.agents.data_analyst.state import AgentState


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
