"""GUARD/01：同工具失败熔断测试。

覆盖：① 成功清零；② 连续失败累计到阈值触发；③ 成功一次重置后不再触发；
④ 多工具只返回字典序最小的；⑤ max_n=0 关闭；⑥ 集成：executor 循环里触发熔断。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.fail_guard import (
    last_error_of,
    observe_step,
    tripped_tool,
)
from app.core.agents.data_analyst.state import ToolResult
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm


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
    get_settings().fail_guard_max = 3  # 恢复默认，防污染后续测试
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def test_observe_success_resets_counter():
    counters: dict[str, int] = {}
    observe_step("sql_query", True, counters)
    observe_step("sql_query", True, counters)
    assert counters["sql_query"] == 2
    observe_step("sql_query", False, counters)
    assert counters["sql_query"] == 0


def test_tripped_at_threshold():
    counters = {"sql_query": 3, "python_analysis": 1}
    assert tripped_tool(counters, 3) == "sql_query"


def test_success_breaks_streak():
    counters = {"sql_query": 2}
    observe_step("sql_query", False, counters)
    assert tripped_tool(counters, 3) is None


def test_multi_tool_returns_lexicographic_min():
    counters = {"zool": 5, "alpha": 5}
    assert tripped_tool(counters, 3) == "alpha"


def test_max_zero_disables():
    counters = {"sql_query": 100}
    assert tripped_tool(counters, 0) is None
    assert tripped_tool(counters, -1) is None


def test_last_error_of():
    rs = [ToolResult(step_id="s1", tool="x", status="SUCCESS", output={})]
    assert last_error_of(rs) == ""
    rs.append(ToolResult(step_id="s2", tool="x", status="FAILED", error="boom"))
    assert last_error_of(rs) == "boom"


def _mk_plan():
    """6 步**独立**（无依赖），一波全发；前 3 个失败即熔断后 3 个占位。"""
    from app.core.agents.data_analyst.state import AgentState, PlanStep

    st = AgentState(session_id="t-guard", user_query="分析")
    st.plan.steps = [
        PlanStep(id=f"s{i}", tool="http_fetch", objective="取数", action="抓 URL",
                 input={"url": "http://example.invalid"})
        for i in range(6)
    ]
    return st


def test_executor_integration_triggers(env):
    """同一工具连坏 3 步 → 熔断剩余步骤（依赖链，5 波全串行）。"""
    import app.core.agents.data_analyst.nodes as nodes_mod

    st = _mk_plan()
    orig = nodes_mod._run_one_step
    try:
        nodes_mod._run_one_step = (  # type: ignore[assignment]
            lambda step, state: [ToolResult(step_id=step.id, tool=step.tool,
                                            status="FAILED", error="boom")])
        assert get_settings().fail_guard_max == 3
        nodes_mod.run_executor_all(st)
    finally:
        nodes_mod._run_one_step = orig  # type: ignore[assignment]

    trig = st.metadata.get("fail_guard_triggered")
    assert trig is not None, "应触发熔断"
    assert trig["tool"] == "http_fetch"
    assert trig["count"] >= 3
    # last_error 取的是真实失败结果（不含"熔断"占位）
    assert "熔断" not in trig["last_error"]
    # 一波内即时熔断：前 3 步记录真实失败结果，后 3 步只留占位（error 含"熔断"）
    by_id = {r.step_id: r for r in st.tool_results}
    for sid in ("s0", "s1", "s2"):
        assert sid in by_id and by_id[sid].status == "FAILED"
        assert "熔断" not in by_id[sid].error
    for sid in ("s3", "s4", "s5"):
        assert sid in by_id, f"{sid} 应被熔断占位"
        assert "熔断" in by_id[sid].error


def test_executor_integration_disabled(env):
    """fail_guard_max=0 → 熔断关闭，循环正常走完，metadata 不写触发记录。"""
    import app.core.agents.data_analyst.nodes as nodes_mod

    st = _mk_plan()
    orig = nodes_mod._run_one_step
    try:
        nodes_mod._run_one_step = (  # type: ignore[assignment]
            lambda step, state: [ToolResult(step_id=step.id, tool=step.tool,
                                            status="FAILED", error="boom")])
        get_settings().fail_guard_max = 0  # 直接关
        nodes_mod.run_executor_all(st)
    finally:
        nodes_mod._run_one_step = orig  # type: ignore[assignment]
        get_settings.cache_clear()

    assert "fail_guard_triggered" not in st.metadata
    # 6 步全跑完，无熔断占位（熔断时 error 含"熔断"）
    assert not any("熔断" in r.error for r in st.tool_results)
    assert {r.step_id for r in st.tool_results} == {"s0", "s1", "s2", "s3", "s4", "s5"}
