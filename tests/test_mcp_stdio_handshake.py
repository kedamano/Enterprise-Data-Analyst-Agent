"""D50 残留收尾：与**真实 MCP client** 的 stdio 端到端握手。

Spec: docs/specs/MCP/01-adapter.md §4 的 ``[待真实验证]`` 项——本文件把它关掉。

此前 `tests/test_mcp_server.py` 验证的是 server 对象与协议契约
（`list_tools` / `call_tool` 的形状），**传输层从未真跑过**：没有一次
「子进程启动 → JSON-RPC initialize 握手 → tools/list → tools/call」的
真实往返。本文件用 MCP 官方 client（`ClientSession` + `stdio_client`）
拉起 `python -m app.core.integrations.mcp_server` 子进程，走完整链路：

1. **握手与发现**：initialize 成功，`list_tools()` 恰好返回 8 个只读工具，
   每个都带 `read_only_hint=True` 与非空 input_schema。
2. **调用与鉴权**：stdio 传输无按请求 key 通道，接入层显式钉**匿名**
   （fail-closed：AUTH 开启时匿名无任何权限，不静默继承 AUTH_KEYS）。
   即便子进程配了 analyst 身份，工具调用仍权限被拒且**未被执行**；
   要按身份放开请走 HTTP 传输并按请求带 ``X-API-Key``。

不联网、不起 HTTP server——stdio 子进程即全部。Mock LLM（`run_stdio`
里 `setdefault`）保证 stdout 无启动噪音、不触外部网络。
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from app.config import get_settings
from app.infrastructure.llm.router import reset_llm

ROOT = Path(__file__).resolve().parent.parent
READONLY_TOOLS = {"schema_search", "knowledge_search", "dataset_profile",
                  "sql_query", "freeform", "file_read", "file_grep",
                  "parse_semi_structured"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    """子进程**只**继承 os.environ——settings 必须在 spawn 前备好并复原。"""
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    get_settings.cache_clear()
    reset_llm()
    yield tmp_path
    get_settings.cache_clear()
    reset_llm()


def _db(monkeypatch, tmp_path: Path) -> None:
    db = tmp_path / "mcp_stdio.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sales (region TEXT, revenue REAL)")
    con.executemany("INSERT INTO sales VALUES (?,?)", [("华东", 1.2), ("华北", 0.8)])
    con.commit()
    con.close()
    monkeypatch.setenv("DATA_DB_URL", f"sqlite:///{db.as_posix()}")


from app.core.security import auth as _sec
from app.core.tools import REGISTRY as _REGISTRY


def _spy(monkeypatch, name: str) -> list:
    """在**当前进程**记录某工具是否真被执行（权限被拒时它不应被触达）。"""
    real = _REGISTRY[name]
    calls: list = []

    def wrapped(*a, **k):
        calls.append((a, k))
        return real(*a, **k)

    monkeypatch.setitem(_REGISTRY, name, wrapped)
    return calls


def _role_env(monkeypatch, roles: list[str]) -> None:
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("AUTH_KEYS", json.dumps(
        [{"key": "k", "user_id": "u", "roles": roles}]))


async def _handshake(extra_env: dict | None = None):
    """拉起真实子进程并完成 initialize，返回 (session, cleanup)。"""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    if extra_env:
        env.update(extra_env)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.core.integrations.mcp_server"],
        env=env,
        cwd=str(ROOT),
    )
    cm = stdio_client(params)
    read, write = await cm.__aenter__()
    session_cm = ClientSession(read, write)
    session = await session_cm.__aenter__()
    await session.initialize()

    async def _cleanup():
        await session_cm.__aexit__(None, None, None)
        await cm.__aexit__(None, None, None)

    return session, _cleanup


def test_stdio_handshake_list_tools(env):
    async def go():
        session, cleanup = await _handshake()
        try:
            res = await session.list_tools()
            tools = list(res.tools)
            names = {t.name for t in tools}
            assert names == READONLY_TOOLS, names
            for t in tools:
                assert t.description, f"{t.name} 缺描述"
                assert t.input_schema, f"{t.name} 缺 input_schema"
                assert t.annotations is not None and t.annotations.read_only_hint is True
        finally:
            await cleanup()

    asyncio.run(go())


def test_stdio_call_tool_permission_denied(env, monkeypatch):
    _db(monkeypatch, env)
    _role_env(monkeypatch, ["analyst"])  # 配高权 key 也不会被 stdio 继承
    executed = _spy(monkeypatch, "sql_query")

    async def go():
        session, cleanup = await _handshake()
        try:
            res = await session.call_tool(
                "sql_query", {"sql": "SELECT 1", "database": "default"})
            assert res.is_error is True
            text = "\n".join(getattr(c, "text", "") for c in res.content)
            assert "权限不足" in text
        finally:
            await cleanup()

    asyncio.run(go())
    assert executed == [], "权限被拒时工具不应被执行"


def test_stdio_identity_fail_closed(env, monkeypatch):
    """fail-closed：stdio 无 key 通道 → 钉匿名。

    即便 AUTH_KEYS 配了 analyst，stdio 子进程也不继承——匿名在 AUTH 开启时
    无任何权限，所以 ``schema_search`` 权限被拒且工具**未被执行**。要按身份
    调用请走 HTTP 传输并按请求带 ``X-API-Key``。
    """
    _db(monkeypatch, env)
    _role_env(monkeypatch, ["analyst"])
    executed = _spy(monkeypatch, "schema_search")

    async def go():
        session, cleanup = await _handshake()
        try:
            res = await session.call_tool("schema_search", {"query": "sales"})
            assert res.is_error is True
            text = "\n".join(getattr(c, "text", "") for c in res.content)
            assert "权限不足" in text
        finally:
            await cleanup()

    asyncio.run(go())
    assert executed == [], "匿名（无权限）时工具不应被执行"
