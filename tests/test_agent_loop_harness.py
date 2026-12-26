"""HARNESS/02：单循环 harness 增强契约测试。

覆盖：
- 完整分析师 system prompt（system.md + loop.md）与循环控制工具暴露；
- 同一轮多个独立数据工具并发执行、结果按序落盘；
- 工具历史压缩 + 归档 + read_archive 回读；
- update_todo 任务清单与计划自动播种；
- load_skill 渐进式技能加载；
- submit_report 结构化字段回填；
- delegate_task 子 agent 委托。
"""
from __future__ import annotations

import threading

import pytest

from app.config import get_settings
from app.core.agents.data_analyst import agent_loop
from app.core.agents.data_analyst.agent_loop import (
    FINISH_TOOL,
    _apply_submit_metadata,
    run_agent_loop,
)
from app.core.agents.data_analyst.state import AgentState, PlanModel, ToolResult
from app.core.harness.loop_runtime import (
    DELEGATE_TOOL,
    LOAD_SKILL_TOOL,
    READ_ARCHIVE_TOOL,
    TODO_TOOL,
    compact_tool_history,
    seed_todos_from_plan,
)


def _enable(monkeypatch, **flags):
    get_settings.cache_clear()
    s = get_settings()
    for k, v in flags.items():
        monkeypatch.setattr(s, k, v, raising=False)
    return s


@pytest.fixture()
def state():
    return AgentState(session_id="s_harness", user_query="分析上季度各区域营收变化", mode="full")


class _ScriptedLLM:
    def __init__(self, script):
        self._script = list(script)
        self.calls = []

    def complete_with_tools(self, system, user, tools, tool_choice="auto",
                            stage="", temperature=None):
        self.calls.append({
            "system": system,
            "user": user,
            "tools": [t["function"]["name"] for t in tools],
            "tool_schemas": {t["function"]["name"]: t["function"] for t in tools},
            "stage": stage,
        })
        step = self._script.pop(0) if self._script else {"tool_calls": [], "content": ""}
        return step

    def complete(self, system, user, stage="", json_mode=False, temperature=None):
        return ""


def _patch_llm(monkeypatch, llm):
    import app.infrastructure.llm.router as router
    monkeypatch.setattr(router, "_llm", llm, raising=False)


class TestLoopPromptAndTools:
    def test_system_prompt_uses_analyst_methodology_and_loop_rules(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告\n\n## 结论\n\n暂无数据。"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None and out.status == "REPORT"
        system = llm.calls[0]["system"]
        assert "Autonomous Analysis Loop" in system
        assert "Evidence before claims" in system
        assert "Decompose a total change" in system
        assert "Security and Input Isolation" in system
        names = llm.calls[0]["tools"]
        for name in (TODO_TOOL, LOAD_SKILL_TOOL, READ_ARCHIVE_TOOL, FINISH_TOOL):
            assert name in names, f"{name} 应暴露给循环模型"
        finish_schema = llm.calls[0]["tool_schemas"][FINISH_TOOL]["parameters"]
        assert "key_findings" in finish_schema["properties"]
        assert "limitations" in finish_schema["properties"]


class TestParallelToolCalls:
    def test_multiple_data_tools_run_concurrently_and_keep_order(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False, agent_loop_parallel_tools_enabled=True)
        barrier = threading.Barrier(2)
        import contextvars
        principal = contextvars.ContextVar("principal", default="anon")

        def fake_execute(step_id, tool, params, session_id=""):
            assert principal.get() == "analyst", "并行线程必须继承 RBAC/trace 上下文"
            barrier.wait(timeout=5)
            return ToolResult(
                step_id=step_id, tool=tool, status="SUCCESS",
                input=params,
                output={"ok": True, "columns": ["x"], "rows": [{"x": 1}]},
            )

        monkeypatch.setattr("app.core.tools.execute_tool", fake_execute)
        llm = _ScriptedLLM([
            {"tool_calls": [
                {"name": "schema_search", "arguments": {"query": "revenue"}},
                {"name": "knowledge_search", "arguments": {"query": "revenue"}},
            ], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL,
                             "arguments": {"report": "# 报告\n\n## 结论\n\n营收 1。"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)

        seen = []
        token = principal.set("analyst")
        try:
            out = run_agent_loop(
                state, on_step=lambda s: seen.append(s.metadata.get("agent_loop_iteration")))
        finally:
            principal.reset(token)
        assert out is not None and out.status == "REPORT"
        assert [tr.tool for tr in out.tool_results] == ["schema_search", "knowledge_search"]
        assert [tr.step_id for tr in out.tool_results] == ["loop_s1_1", "loop_s1_2"]
        assert out.metadata["agent_loop_parallel"]["workers"] == 2
        assert seen == [1, 1], "每个真实工具执行后都应触发一次进度回调"

    def test_parallel_can_be_disabled(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False, agent_loop_parallel_tools_enabled=False)
        order = []

        def fake_execute(step_id, tool, params, session_id=""):
            order.append(tool)
            return ToolResult(step_id=step_id, tool=tool, status="SUCCESS",
                              output={"ok": True, "rows": [{"x": 1}]})

        monkeypatch.setattr("app.core.tools.execute_tool", fake_execute)
        _patch_llm(monkeypatch, _ScriptedLLM([
            {"tool_calls": [
                {"name": "schema_search", "arguments": {"query": "a"}},
                {"name": "knowledge_search", "arguments": {"query": "b"}},
            ], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}],
             "content": ""},
        ]))
        out = run_agent_loop(state)
        assert out is not None and out.status == "REPORT"
        assert order == ["schema_search", "knowledge_search"]


class TestContextCompaction:
    def test_old_results_compact_recent_keep_sample_and_archive(self, monkeypatch):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        st = AgentState(session_id="s_compact", user_query="q", mode="full")
        for n in range(8):
            st.tool_results.append(ToolResult(
                step_id=f"loop_s{n + 1}", tool="sql_query", status="SUCCESS",
                input={"sql": f"SELECT * FROM t WHERE n={n}"},
                output={"ok": True, "columns": ["id", "value"],
                        "rows": [{"id": i, "value": f"row-{n}-{i}"} for i in range(100)]},
            ))
        history, diag = compact_tool_history(st, max_chars=3000, recent=2)
        assert diag["compacted"] is True
        assert diag["omitted"] >= 0
        assert diag["chars"] <= 3000
        assert len(history) <= 8
        # 最近一条保留 8 行样本并归档；旧条目只留 2 行摘要
        assert len(history[-1]["output"]["sample"]) == 8
        assert history[-1].get("archive_key")
        assert len(history[0]["output"]["sample"]) == 2
        assert history[0]["output"]["row_count"] == 100

    def test_read_archive_returns_full_payload(self, monkeypatch):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        st = AgentState(session_id="s_archive", user_query="q", mode="full")
        st.tool_results.append(ToolResult(
            step_id="loop_s1", tool="sql_query", status="SUCCESS",
            output={"ok": True, "columns": ["id", "value"],
                    "rows": [{"id": i, "value": f"payload-{i}"} for i in range(100)]},
        ))
        history, diag = compact_tool_history(st, max_chars=5000, recent=1)
        key = history[-1]["archive_key"]
        assert key in diag["archived_keys"]
        from app.core.harness.loop_runtime import render_archive_reads, run_loop_control
        res = run_loop_control(READ_ARCHIVE_TOOL, {"archive_key": key}, st)
        assert res["ok"] is True
        assert "payload-99" in res["content"]
        assert "payload-99" in render_archive_reads(st)


class TestTodoAndSkills:
    def test_seed_todos_from_plan(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x")
        state.plan = PlanModel.model_validate({
            "goal": "g",
            "steps": [
                {"id": "s1", "objective": "查 schema", "action": "a", "tool": "schema_search"},
                {"id": "s2", "objective": "取营收", "action": "b", "tool": "sql_query"},
            ],
        })
        todos = seed_todos_from_plan(state)
        assert len(todos) == 2
        assert state.metadata["agent_loop_todos_source"] == "plan"
        assert all(t["status"] == "pending" for t in todos)

    def test_update_todo_tool_updates_state_and_next_prompt(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": TODO_TOOL, "arguments": {"todos": [
                {"content": "核对口径", "status": "completed"},
                {"content": "取数", "status": "in_progress"},
            ]}}], "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None and out.status == "REPORT"
        assert [t["content"] for t in out.metadata["agent_loop_todos"]] == ["核对口径", "取数"]
        assert out.metadata["agent_loop_todos"][0]["status"] == "completed"
        assert "取数" in llm.calls[1]["user"]
        assert out.metadata["agent_loop_control_calls"][0]["tool"] == TODO_TOOL

    def test_load_skill_injects_body_into_next_prompt(self, monkeypatch, state, tmp_path):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False, skills_dir=str(tmp_path))
        from app.core.skills import get_skill_store
        skill = get_skill_store().create(
            "口径核对", description="核对指标口径", body="先锁分子分母，再比较时间窗。")
        sid = skill["id"]
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": LOAD_SKILL_TOOL, "arguments": {"skill_id": sid}}],
             "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None and out.status == "REPORT"
        assert "先锁分子分母" in llm.calls[1]["user"]
        assert out.metadata["agent_loop_loaded_skills"][0]["skill_id"] == sid
        assert sid in llm.calls[0]["system"], "技能目录应出现在 system prompt"


class TestSseHarnessFields:
    def test_sse_event_carries_todos_and_compaction(self, monkeypatch):
        from fastapi.testclient import TestClient

        import app.api.routes.chat as chat
        import app.main as main

        snap = AgentState(session_id="sse_harness", user_query="q", status="FINISH")
        snap.metadata["agent_loop_todos"] = [
            {"content": "核对口径", "status": "completed"},
            {"content": "写报告", "status": "in_progress"},
        ]
        snap.metadata["agent_loop_context_compaction"] = {
            "compacted": True, "omitted": 2, "kept": 4, "total_results": 6,
        }
        monkeypatch.setattr(chat, "stream_analysis", lambda *a, **kw: iter([snap]))

        with TestClient(main.app).stream(
                "POST", "/api/v1/chat/analyze/stream", json={"query": "q"}) as r:
            text = "".join(r.iter_text())
        assert "核对口径" in text
        assert "agent_loop_context_compaction" not in text
        assert '"compacted": true' in text


class TestStructuredSubmitAndSubagent:
    def test_apply_submit_metadata_folds_findings_and_limitations(self):
        st = AgentState(session_id="s_submit", user_query="q", mode="full")
        _apply_submit_metadata(st, {
            "report": "# 报告",
            "key_findings": ["华东营收下降 12%", "华南持平"],
            "limitations": ["缺少退款明细"],
            "confidence": 0.8,
        })
        assert [f.finding for f in st.analysis.findings] == ["华东营收下降 12%", "华南持平"]
        assert st.analysis.limitations == ["缺少退款明细"]
        assert st.metadata["agent_loop_submit_confidence"] == 0.8

    def test_goal_judge_intercepts_early_delivery_once(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False, goal_judge_enabled=True,
                goal_judge_max_extra_replans=1)
        from app.core.agents.data_analyst import goal_judge

        monkeypatch.setattr(goal_judge, "judge_goal", lambda s: goal_judge.GoalVerdict(
            satisfied=False, confidence=0.8, missing=["缺少区域拆分"],
            next_objectives=["按区域拆分营收"],
        ))
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 初稿"}}],
             "content": ""},
            {"tool_calls": [{"name": "schema_search", "arguments": {"query": "revenue"}}],
             "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 终稿"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None and out.status == "REPORT"
        assert out.report == "# 终稿"
        assert out.metadata["goal_judge_replans"] == 1
        assert "goal_judge_feedback" in llm.calls[1]["user"]
        assert "按区域拆分营收" in llm.calls[1]["user"]

    def test_delegate_task_tool_exposed_and_result_injected(self, monkeypatch, state):
        _enable(monkeypatch, agent_loop_enabled=True, mock_llm=False, llm_api_key="x",
                prompt_guard_enabled=False, subagent_delegation_enabled=True)
        from app.core.agents.data_analyst import subagent

        def fake_run(task_brief, *, evidence=None, persona="", tier=None, max_chars=None):
            return {"ok": True, "result": {"answer": "独立复核：结论成立"},
                    "error": None, "chars": 20}

        monkeypatch.setattr(subagent, "run_subagent", fake_run)
        llm = _ScriptedLLM([
            {"tool_calls": [{"name": DELEGATE_TOOL,
                             "arguments": {"task_brief": "复核华东营收结论"}}],
             "content": ""},
            {"tool_calls": [{"name": FINISH_TOOL, "arguments": {"report": "# 报告"}}],
             "content": ""},
        ])
        _patch_llm(monkeypatch, llm)
        out = run_agent_loop(state)
        assert out is not None and out.status == "REPORT"
        assert DELEGATE_TOOL in llm.calls[0]["tools"]
        assert "独立复核：结论成立" in llm.calls[1]["user"]
        assert out.metadata["agent_loop_subagent_results"][0]["ok"] is True
