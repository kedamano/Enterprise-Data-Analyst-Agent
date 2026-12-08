"""TOOL/01：协议层原生 function-calling（``tools=`` / ``tool_choice=``）。

覆盖三件事：
1. ``OpenAILLM`` 把 ``tools`` 透传到 OpenAI 兼容端点，并解析 ``tool_calls``；
2. ``MockLLM`` 离线返回空 tool_calls（不假装支持）；
3. Planner 在开关关闭 / 无 tool_calls 时回退 JSON 计划器。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.config import Settings, get_settings
from app.core.agents.data_analyst import planner_native
from app.infrastructure.llm.router import MockLLM, OpenAILLM


def _fake_llm(message, capture):
    class FakeCompletions:
        def create(self, **kwargs):
            capture.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=message)],
                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
            )

    class FakeChat:
        completions = FakeCompletions()

    class FakeClient:
        chat = FakeChat()

    llm = OpenAILLM.__new__(OpenAILLM)
    llm._settings = Settings(_env_file=None, llm_api_key="x", llm_base_url="https://x", llm_model="m")
    llm._client = FakeClient()
    llm._breaker = lambda fn, count_failure=None: fn()
    return llm


def test_openai_llm_passes_tools_and_parses_tool_calls():
    fn = SimpleNamespace(name="schema_search", arguments=json.dumps({"q": "营收"}))
    msg = SimpleNamespace(content="", tool_calls=[SimpleNamespace(function=fn)])
    capture = {}
    llm = _fake_llm(msg, capture)

    out = llm.complete_with_tools(
        "sys", "user",
        [{"type": "function", "function": {"name": "schema_search", "parameters": {}}}],
    )
    assert capture["tools"][0]["function"]["name"] == "schema_search"
    assert capture["tool_choice"] == "auto"
    assert capture["response_format"] is None, "tools 与 json_object 互斥"
    assert out["tool_calls"] == [{"name": "schema_search", "arguments": {"q": "营收"}}]


def test_mock_llm_native_tools_returns_empty_calls():
    out = MockLLM().complete_with_tools("s", "u", [{"type": "function", "function": {"name": "x", "parameters": {}}}])
    assert out["tool_calls"] == []
    assert "mock" in out["content"].lower()


def test_openai_tools_schema_built_from_tool_specs():
    tools = planner_native._openai_tools(["schema_search", "不存在的工具"])
    names = [t["function"]["name"] for t in tools]
    assert "schema_search" in names
    assert "不存在的工具" not in names


def test_tool_calls_to_plan_is_linear_dependency_chain():
    plan = planner_native._tool_calls_to_plan(
        [
            {"name": "schema_search", "arguments": {"q": "x"}},
            {"name": "sql_query", "arguments": {"sql": "select 1"}},
        ],
        goal="g",
    )
    assert [s.tool for s in plan.steps] == ["schema_search", "sql_query"]
    assert plan.steps[0].dependencies == []
    assert plan.steps[1].dependencies == [plan.steps[0].id]


def test_native_plan_disabled_by_default(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "native_tool_calling_enabled", False)
    state = SimpleNamespace(
        user_query="q", context=SimpleNamespace(objective="o"),
        session_id="s", metadata={},
    )
    assert planner_native.try_native_plan(state, {"available_tools": ["schema_search"]}) is None


def test_native_plan_mock_falls_back(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "native_tool_calling_enabled", True)
    # Mock 路径直接返回 None（回退 JSON 计划器），不真正调用 LLM
    monkeypatch.setattr(type(settings), "use_mock_llm", property(lambda self: True))
    state = SimpleNamespace(
        user_query="q", context=SimpleNamespace(objective="o"),
        session_id="s", metadata={},
    )
    assert planner_native.try_native_plan(state, {"available_tools": ["schema_search"]}) is None
