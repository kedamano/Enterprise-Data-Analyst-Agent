"""网关把 ``tool_calls[].function.name`` 吞成空串时的工具名反推契约。

真实端点（dsh / minimax）返回的 tool_call 只有 arguments、name 为空，单循环会
报"未知工具"。``_infer_tool_name_from_args`` 按参数键与 schema 反推，且：
* 一个键都对不上 → 返回空串（宁可显式报未知，也不瞎猜执行）；
* 同分取声明顺序靠前者（稳定、可预测）；
* ``required`` 全部命中额外加权。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.infrastructure.llm.router import (
    OpenAILLM,
    _infer_tool_name_from_args,
    _infer_tool_name_from_text,
)


def _tool(name, props, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "parameters": {
                "type": "object",
                "properties": {k: {"type": "string"} for k in props},
                "required": required or [],
            },
        },
    }


_TOOLS = [
    _tool("schema_search", ["query", "limit"], required=["query"]),
    _tool("sql_query", ["sql"], required=["sql"]),
    _tool("dataset_profile", ["table", "sql"]),
]


def test_infers_by_argument_keys():
    assert _infer_tool_name_from_args(_TOOLS, {"sql": "select 1"}) == "sql_query"
    assert _infer_tool_name_from_args(_TOOLS, {"query": "营收"}) == "schema_search"


def test_required_hits_break_ties():
    # {"query"} 命中 schema_search.required → 得分高于纯 properties 命中
    assert _infer_tool_name_from_args(_TOOLS, {"query": "x", "limit": 5}) == "schema_search"


def test_no_matching_key_returns_empty():
    assert _infer_tool_name_from_args(_TOOLS, {"unknown": 1}) == ""


def test_empty_args_or_tools_returns_empty():
    assert _infer_tool_name_from_args(_TOOLS, {}) == ""
    assert _infer_tool_name_from_args([], {"sql": "select 1"}) == ""
    assert _infer_tool_name_from_args(None, {"sql": "select 1"}) == ""


def test_empty_name_empty_content_triggers_required_retry():
    """空名 + 空 content：补名重试用 auto + 强制给名提示并关闭 reasoning。"""
    from app.infrastructure.llm.router import get_settings as _gs  # noqa: F401
    import app.config as _cfg

    class _FakeLLM(OpenAILLM):
        def __init__(self):
            self._settings = _cfg.get_settings()
            self.calls = []

        def _complete_chain(self, *, system, content, stage, json_mode, temperature,
                            primary=None, tools=None, tool_choice="auto",
                            extra_body_override=None):
            self.calls.append({"tool_choice": tool_choice,
                               "extra_body_override": extra_body_override,
                               "content": content})
            if len(self.calls) == 1:
                fn = SimpleNamespace(name="", arguments="{}")
                return SimpleNamespace(content="", tool_calls=[SimpleNamespace(function=fn)])
            fn = SimpleNamespace(name="sql_query", arguments='{"sql": "select 1"}')
            return SimpleNamespace(content="", tool_calls=[SimpleNamespace(function=fn)])

    llm = _FakeLLM()
    out = llm._do_complete_with_tools(
        "sys", "user", _TOOLS, tool_choice="auto", stage="agent_loop",
    )
    assert out["tool_calls"][0]["name"] == "sql_query"
    assert out["tool_calls"][0]["arguments"] == {"sql": "select 1"}
    # 第二次是补名重试：auto（网关不支持 required）+ 显式关闭 reasoning + 带强制给名提示
    assert llm.calls[1]["tool_choice"] == "auto"
    assert llm.calls[1]["extra_body_override"] == {}
    assert "带明确 name" in llm.calls[1]["content"]


def test_retry_still_unnamed_keeps_original():
    """补名重试仍无名：保留原始空名调用（交给上层熔断），不抛错。"""
    import app.config as _cfg

    class _FakeLLM(OpenAILLM):
        def __init__(self):
            self._settings = _cfg.get_settings()
            self.calls = 0

        def _complete_chain(self, **kw):
            self.calls += 1
            fn = SimpleNamespace(name="", arguments="{}")
            return SimpleNamespace(content="", tool_calls=[SimpleNamespace(function=fn)])

    llm = _FakeLLM()
    out = llm._do_complete_with_tools("sys", "user", _TOOLS, stage="agent_loop")
    assert out["tool_calls"][0]["name"] == ""
    assert llm.calls == 2  # 一次主调用 + 一次补名重试


def test_ties_prefer_declaration_order():
    # {"sql"} 同时命中 sql_query 与 dataset_profile（各 1 分）→ 取声明在前者
    tools = [_tool("dataset_profile", ["table", "sql"]), _tool("sql_query", ["sql"])]
    assert _infer_tool_name_from_args(tools, {"sql": "select 1"}) == "dataset_profile"


# ---- content 意图反推（参数为 {} 时唯一可依据）----

def _orch(name, desc):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": {}}}}


_ORCH = [
    _orch("make_plan", "生成分析计划"),
    _orch("analyze_findings", "归纳发现"),
    _orch("reflect_quality", "质量复核"),
    _orch("submit_report", "交付报告"),
]


def test_text_infer_chinese_intent():
    assert _infer_tool_name_from_text("我将先生成分析计划", _ORCH) == "make_plan"
    assert _infer_tool_name_from_text("现在归纳发现", _ORCH) == "analyze_findings"


def test_text_infer_english_intent():
    text = "I'll start by generating an analysis plan for this query."
    assert _infer_tool_name_from_text(text, _ORCH) == "make_plan"


def test_text_infer_empty_or_no_match():
    assert _infer_tool_name_from_text("", _ORCH) == ""
    assert _infer_tool_name_from_text("hello world", _ORCH) == ""
    assert _infer_tool_name_from_text("生成分析计划", []) == ""


def test_text_infer_only_considers_declared_tools():
    # make_plan 不在本轮 tools 里 → 不能派出去
    tools = [t for t in _ORCH if t["function"]["name"] != "make_plan"]
    assert _infer_tool_name_from_text("生成分析计划", tools) == ""


def test_text_infer_longer_phrase_wins():
    tools = _ORCH + [_orch("execute_plan", "执行计划")]
    # "executing the analysis plan" 既含 "an analysis plan"（make_plan）又含更长短语
    # → execute_plan
    text = "Next I am executing the analysis plan step by step."
    assert _infer_tool_name_from_text(text, tools) == "execute_plan"


def test_text_infer_real_minimax_paraphrases():
    # 真实 dsh/minimax 空名调用里观测到的 content 原句
    tools = _ORCH + [
        _orch("schema_search", "搜索表结构 / 发现可用的数据表"),
        _orch("execute_plan", "按依赖执行当前计划里的全部数据步骤"),
    ]
    assert _infer_tool_name_from_text("我先制定分析计划。", tools) == "make_plan"
    assert _infer_tool_name_from_text(
        "I'll start by planning the analysis to compare regional revenue performance.", tools
    ) == "make_plan"
    assert _infer_tool_name_from_text(
        "I'll start by exploring what data is available for regional revenue analysis.", tools
    ) == "schema_search"
    assert _infer_tool_name_from_text(
        "I'll start by understanding what data is available for this analysis.", tools
    ) == "schema_search"
    # 32k 真实 r4 批次里观测到的空名 content 原句
    assert _infer_tool_name_from_text(
        "I'll start by reviewing what data is available for this analysis.", tools
    ) == "schema_search"
    assert _infer_tool_name_from_text(
        "I'll start by creating an analysis plan for this revenue decline investigation.", tools
    ) == "make_plan"
    assert _infer_tool_name_from_text(
        "I'll start by creating an analysis plan for this task.", tools
    ) == "make_plan"
    assert _infer_tool_name_from_text(
        "I'll start by making a plan to structure this analysis, since the key question "
        "requires both a statistical significance check.", tools
    ) == "make_plan"
    assert _infer_tool_name_from_text(
        "我先把已收集的证据归纳成结构化发现。", tools
    ) == "analyze_findings"


# ---- 集成：_do_complete_with_tools 空名分支真的接线 ----

def _fake_msg(name, arguments, content=""):
    return SimpleNamespace(
        tool_calls=[SimpleNamespace(
            function=SimpleNamespace(name=name, arguments=arguments))],
        content=content,
    )


def _llm_with(monkeypatch, msg):
    from app.config import get_settings
    llm = OpenAILLM(get_settings())
    monkeypatch.setattr(llm, "_complete_chain", lambda **kw: msg)
    return llm


def test_complete_with_tools_infers_name_from_text_when_args_empty(monkeypatch):
    llm = _llm_with(monkeypatch, _fake_msg("", "{}", "I'll start by generating an analysis plan."))
    out = llm._do_complete_with_tools("sys", "user", _ORCH, stage="loop")
    assert out["tool_calls"] == [{"name": "make_plan", "arguments": {}}]


def test_complete_with_tools_keeps_name_when_present(monkeypatch):
    llm = _llm_with(monkeypatch, _fake_msg("analyze_findings", "{}"))
    out = llm._do_complete_with_tools("sys", "user", _ORCH, stage="loop")
    assert out["tool_calls"][0]["name"] == "analyze_findings"
