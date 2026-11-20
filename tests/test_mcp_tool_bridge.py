"""P1-3：外部 MCP 工具接入 Agent 调用链。

`mcp` 包未安装 → 全部用 **fake transport**（注入 probe / call_fn），但走的是
真实的 `register_mcp_tools` + `execute_tool` 路径（审计 / 脱敏 / 截断 / 限流都在）。
"""
from __future__ import annotations

import json
import time

import pytest

import app.core.tools as tools
from app.config import get_settings
from app.core.integrations.mcp_client import registry as mcp_registry
from app.core.integrations.mcp_client.registry import (
    MCPToolBinding,
    build_mcp_tools,
    load_enabled_servers,
    register_mcp_tools,
    unregister_mcp_tools,
)
from app.core.security.masking import apply_masking


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """每个用例独立 server 配置 + 独立审计文件 + 空 probe 缓存。"""
    cfg = tmp_path / "mcp_servers.json"
    settings = get_settings()
    monkeypatch.setattr(settings, "mcp_servers_path", str(cfg))
    monkeypatch.setattr(settings, "mcp_servers_enabled", True)
    # registry 每次现取 get_settings()；固定到同一个实例，避免其它模块缓存出另一个对象。
    monkeypatch.setattr(mcp_registry, "_settings", lambda: settings)
    monkeypatch.setattr(get_settings(), "mcp_client_timeout_s", 2.0)
    audit = tmp_path / "tool_audit.jsonl"
    monkeypatch.setattr(tools, "AUDIT_LOG", audit)
    mcp_registry._clear_probe_cache()
    unregister_mcp_tools(tools.REGISTRY)
    yield
    unregister_mcp_tools(tools.REGISTRY)
    mcp_registry._clear_probe_cache()


def _write_servers(tmp_path, servers: list[dict]) -> None:
    path = tmp_path / "mcp_servers.json"
    path.write_text(json.dumps({"servers": servers}, ensure_ascii=False), encoding="utf-8")
    # store 是进程级单例（按路径字符串缓存）；同一 tmp 路径复用时会读到旧内容。
    from app.core.integrations.mcp_client import store as store_mod

    store_mod._STORE = None
    store_mod._STORE_PATH = None


def _server(sid: str = "time", read_only: bool = True, **extra) -> dict:
    return {"id": sid, "name": sid, "transport": "stdio", "command": "fake",
            "args": [], "env": {}, "enabled": True, "read_only": read_only, **extra}


def _probe_ok(tools_list: list[dict]):
    def _fake(server, timeout_s):
        return {"ok": True, "tools": tools_list, "tool_count": len(tools_list),
                "error": None, "error_kind": None, "latency_ms": 1, "target": "fake"}

    return _fake


def _probe_fail(error: str = "连接超时（>2s）", kind: str = "timeout"):
    def _fake(server, timeout_s):
        return {"ok": False, "tools": [], "tool_count": 0, "error": error,
                "error_kind": kind, "latency_ms": 1, "target": "fake"}

    return _fake


def _fake_call(payload: dict, delay_s: float = 0.0, long_text: str = ""):
    def _call(server, tool_name, arguments, timeout_s):
        if delay_s:
            time.sleep(delay_s)
        text = long_text or json.dumps(payload)
        return {"ok": True, "content": [{"type": "text", "text": text}],
                "text": text, "structured": payload}

    return _call


# --------------------------------------------------------------------------- #
# 1. 注册 → execute_tool 真能调到
# --------------------------------------------------------------------------- #
def test_registered_external_tool_is_callable_through_execute_tool(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "get_time", "description": "返回当前时间", "input_schema": {"type": "object"}}
    ]))
    monkeypatch.setattr(
        "app.core.integrations.mcp_client.client.call_tool",
        _fake_call({"now": "2026-11-20T10:00:00", "tz": "Asia/Shanghai"}),
    )

    registered = register_mcp_tools(tools.REGISTRY)
    assert registered == {"time": ["mcp__time__get_time"]}

    res = tools.execute_tool("s1", "mcp__time__get_time", {"q": "now"}, "mcp_sess")
    assert res.status == "SUCCESS", res.error
    assert res.output["rows"][0]["tz"] == "Asia/Shanghai"
    # input 只留摘要：大参数不会被原样塞进结果
    assert res.input["tool"] == "mcp__time__get_time"


def test_lazy_registration_on_first_call(tmp_path, monkeypatch):
    """进程启动不 probe；第一次调用才懒加载（冷启动不阻塞主链路）。"""
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "now", "description": "", "input_schema": {}}]))
    monkeypatch.setattr(
        "app.core.integrations.mcp_client.client.call_tool",
        _fake_call({"ok": True}),
    )
    assert "mcp__time__now" not in tools.REGISTRY
    res = tools.execute_tool("s2", "mcp__time__now", {}, "lazy_sess")
    assert res.status == "SUCCESS", res.error


# --------------------------------------------------------------------------- #
# 2. 只读过滤
# --------------------------------------------------------------------------- #
def test_non_read_only_server_is_never_registered(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server("writer", read_only=False)])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "drop_table", "description": "", "input_schema": {}}]))

    registered = register_mcp_tools(tools.REGISTRY)
    assert registered == {"writer": []}
    assert "mcp__writer__drop_table" not in tools.REGISTRY

    res = tools.execute_tool("s3", "mcp__writer__drop_table", {}, "ro_sess")
    assert res.status == "FAILED"
    assert "read_only" in (res.error or "")


def test_read_only_defaults_to_false_in_store(tmp_path):
    from app.core.integrations.mcp_client.store import MCPServerStore

    store = MCPServerStore(tmp_path / "mcp_servers.json")
    item = store.create({"name": "legacy", "transport": "stdio", "command": "cmd"})
    assert item["read_only"] is False, "缺省必须是非只读（宁可少暴露）"


def test_tool_level_read_only_false_is_skipped(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "safe", "description": "", "input_schema": {}},
        {"name": "unsafe", "description": "", "input_schema": {}, "read_only": False},
    ]))
    registered = register_mcp_tools(tools.REGISTRY)
    assert registered["time"] == ["mcp__time__safe"]


# --------------------------------------------------------------------------- #
# 3. 失败 / 超时：结构化失败，不抛异常
# --------------------------------------------------------------------------- #
def test_probe_failure_is_structured_and_never_raises(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_fail())
    registered = register_mcp_tools(tools.REGISTRY)
    assert registered == {"time": []}

    res = tools.execute_tool("s4", "mcp__time__get_time", {}, "fail_sess")
    assert res.status == "FAILED"
    assert res.error_class == "RETRYABLE"
    assert "超时" in (res.error or "")


def test_probe_raises_is_caught(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server()])

    def _boom(server, timeout_s):
        raise RuntimeError("npx exploded")

    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _boom)
    registered = register_mcp_tools(tools.REGISTRY)
    assert registered == {"time": []}


def test_tool_call_timeout_returns_failure(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "slow", "description": "", "input_schema": {}}]))
    binding = build_mcp_tools(timeout_s=0.3)["mcp__time__slow"]
    tools.REGISTRY["mcp__time__slow"] = binding
    raw = binding.invoke({}, call_fn=lambda *a: time.sleep(1.2) or {"ok": True})
    assert raw["ok"] is False and raw["error_kind"] == "timeout"


# --------------------------------------------------------------------------- #
# 4. 审计 + 脱敏 + 截断（复用既有收口）
# --------------------------------------------------------------------------- #
def test_external_call_is_audited_and_masked(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "contacts", "description": "", "input_schema": {}}]))
    big = {"rows": [{"phone": "13800138000", "note": "x" * 40} for _ in range(2100)]}
    monkeypatch.setattr("app.core.integrations.mcp_client.client.call_tool",
                        _fake_call(big, long_text="y" * 30000))

    register_mcp_tools(tools.REGISTRY)
    res = tools.execute_tool("s5", "mcp__time__contacts", {"q": "1" * 500}, "mask_sess")
    assert res.status == "SUCCESS"
    rows = res.output["rows"]
    assert len(rows) <= tools._MAX_ROWS + 1, "外部大 payload 必须按既有行数上限截断"
    assert rows[0]["phone"] != "13800138000", "PII 必须被 apply_masking 掩掉"
    assert len(rows) <= tools._MAX_ROWS + 1, "行数必须按既有上限截断"

    records = [json.loads(ln) for ln in tools.AUDIT_LOG.read_text("utf-8").splitlines()]
    rec = [r for r in records if r["tool"] == "mcp__time__contacts"][0]
    assert rec["permission"] == "READ_DATA"
    assert len(json.dumps(rec["params_sanitized"], ensure_ascii=False)) < 2000, \
        "审计只记参数摘要，不能落外部原始 payload"


def test_plain_text_payload_is_still_masked(tmp_path, monkeypatch):
    """纯文本外部结果也必须进 rows 走 mask_rows，不能让 text 成为脱敏盲区。"""
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "note", "description": "", "input_schema": {}}]))

    def _text_call(server, tool_name, arguments, timeout_s):
        return {"ok": True, "content": [{"type": "text", "text": "联系 13800138000"}],
                "text": "联系 13800138000", "structured": None}

    monkeypatch.setattr("app.core.integrations.mcp_client.client.call_tool", _text_call)
    register_mcp_tools(tools.REGISTRY)
    res = tools.execute_tool("s5b", "mcp__time__note", {}, "text_sess")
    assert res.status == "SUCCESS"
    assert "13800138000" not in json.dumps(res.output, ensure_ascii=False)


def test_external_call_is_recorded_in_state_metadata(tmp_path, monkeypatch):
    """外部调用要能在当前 AgentState.metadata 里溯源（内置工具不受影响）。"""
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "t", "description": "", "input_schema": {}}]))
    monkeypatch.setattr("app.core.integrations.mcp_client.client.call_tool",
                        _fake_call({"v": 1}))
    register_mcp_tools(tools.REGISTRY)

    from app.core.agents.data_analyst.state import AgentState

    state = AgentState(session_id="meta_sess", user_query="x")
    tools.execute_tool("m1", "mcp__time__t", {"q": "1"}, state.session_id)

    calls = state.metadata.get("mcp_calls") or []
    assert len(calls) == 1
    assert calls[0]["tool"] == "mcp__time__t"
    assert calls[0]["server_id"] == "time"
    assert calls[0]["status"] == "SUCCESS"


def test_masking_failure_fails_closed(tmp_path, monkeypatch):
    _serve = _server()
    _write_servers(tmp_path, [_serve])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "t", "description": "", "input_schema": {}}]))
    monkeypatch.setattr("app.core.integrations.mcp_client.client.call_tool",
                        _fake_call({"rows": [{"phone": "13800138000"}]}))
    monkeypatch.setattr("app.core.security.masking.mask_structured",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    register_mcp_tools(tools.REGISTRY)
    res = tools.execute_tool("s6", "mcp__time__t", {}, "mask_fail")
    assert res.status == "SUCCESS"
    assert res.output["rows"] == []


# --------------------------------------------------------------------------- #
# 5. 内置工具零影响 + 命名冲突
# --------------------------------------------------------------------------- #
def test_builtin_registry_is_untouched(tmp_path, monkeypatch):
    builtin = set(tools.REGISTRY)
    assert {"sql_query", "freeform", "python_analysis", "schema_search",
            "dataset_profile", "knowledge_search", "visualization",
            "generate_report", "image_analyze"} <= builtin
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "sql_query", "description": "", "input_schema": {}}]))
    register_mcp_tools(tools.REGISTRY)
    assert tools.REGISTRY["sql_query"].__name__ == "run"
    assert "mcp__time__sql_query" in tools.REGISTRY


def test_builtin_behaviour_unchanged_after_registration(tmp_path, monkeypatch):
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "x", "description": "", "input_schema": {}}]))
    register_mcp_tools(tools.REGISTRY)
    res = tools.execute_tool("s7", "schema_search", {"keyword": "revenue"}, "builtin_sess")
    assert res.status == "SUCCESS"
    assert isinstance(res.output, dict)


def test_builtin_unknown_tool_message_unchanged():
    res = tools.execute_tool("s8", "no_such_tool", {})
    assert res.status == "FAILED" and "未知工具" in (res.error or "")


def test_planner_sees_external_tools(tmp_path, monkeypatch):
    """注册了却不让 planner 看见 = 白注册。这里验证注入 task_context 与 metadata。"""
    settings = get_settings()

    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "weather", "description": "查询天气", "input_schema": {"type": "object"}},
    ]))
    register_mcp_tools(tools.REGISTRY)
    # 本用例要验证“planner 能否看见”，必须避开前序用例留下的同指纹缓存。
    mcp_registry._clear_probe_cache()

    import app.core.agents.data_analyst.nodes as nodes
    from app.core.agents.data_analyst.state import AgentState

    captured: list[dict] = []
    real = nodes.build_user_message

    def _spy(query, ctx, **kw):
        captured.append(dict(ctx))
        return real(query, ctx, **kw)

    monkeypatch.setattr(nodes, "build_user_message", _spy)
    # 不让 planner 真去打模型：这一步只验“外部工具是否被看见”。
    monkeypatch.setattr(nodes, "_llm", lambda stage, prompt: json.dumps({
        "steps": [{"id": "step_1", "objective": "查询天气", "action": "调用外部工具",
                  "tool": "mcp__time__weather", "dependencies": [],
                  "expected_output": "天气", "success_criteria": "返回结果",
                  "input": {"city": "上海"}}]
    }, ensure_ascii=False))
    st = AgentState(session_id="planner_mcp", user_query="今天天气如何")
    nodes.run_planner(st)

    assert captured, "planner 必须被调用"
    assert "mcp__time__weather" in (captured[-1].get("available_tools") or [])
    assert any(t["name"] == "mcp__time__weather"
               for t in captured[-1].get("external_tools") or [])
    assert "mcp__time__weather" in (st.metadata.get("mcp_tools") or [])


def test_registry_does_not_leak_into_tool_specs(tmp_path, monkeypatch):
    """外部工具不能混进 TOOL_SPECS——否则会被 /mcp/tools 反向暴露。"""
    _write_servers(tmp_path, [_server()])
    monkeypatch.setattr("app.core.integrations.mcp_client.client.probe", _probe_ok([
        {"name": "x", "description": "", "input_schema": {}}]))
    register_mcp_tools(tools.REGISTRY)
    assert "mcp__time__x" not in tools.TOOL_SPECS
