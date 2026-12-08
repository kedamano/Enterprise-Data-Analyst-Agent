"""MEM/02：工具级 pitfall 记录测试。

覆盖：① build_pitfall 正常分类；② 空错误返回 None；③ 开关关闭不写；
④ 开关开启后写入 isolated_memory；⑤ 召回按 tool 过滤；⑥ fail-open。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.pitfall import (
    build_pitfall,
    record_tool_failure,
    recall_pitfalls,
)
from app.core.memory import long_term

pytestmark = pytest.mark.quarantine

# QUAR/03：全量 ordering 污染（小组合/单跑全绿），下沉到 quarantine job 非阻塞跑。


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    monkeypatch.setenv("LONG_TERM_PATH", str(tmp_path / "lt.jsonl"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
    long_term.clear_isolated_memory()


def test_build_pitfall_classifies_schema_error():
    entry = build_pitfall("sql_query", "no such column: revenu")
    assert entry is not None
    assert entry["type"] == "lesson"
    assert entry["category"] == "tool_pitfall"
    assert entry["tool"] == "sql_query"
    assert entry["error_class"] == "NON_RETRYABLE"
    assert "no such column" in entry["error_sample"]


def test_build_pitfall_classifies_retryable():
    entry = build_pitfall("http_fetch", "connection reset by peer")
    assert entry is not None
    assert entry["error_class"] == "RETRYABLE"


def test_build_pitfall_empty_error_returns_none():
    assert build_pitfall("sql_query", None) is None
    assert build_pitfall("sql_query", "   ") is None


def test_record_disabled_by_default(env):
    get_settings().pitfall_memory_enabled = False
    with long_term.isolated_memory():
        result = record_tool_failure("sql_query", "no such table")
        assert result is None
        assert long_term._MEMORY_STORE == []


def test_record_enabled_writes(env):
    get_settings().pitfall_memory_enabled = True
    with long_term.isolated_memory():
        record_tool_failure("sql_query", "no such table", tenant="acme")
        record_tool_failure("http_fetch", "timeout", tenant="acme")
        entries = long_term._MEMORY_STORE
        assert len(entries) == 2
        assert {e["tool"] for e in entries} == {"sql_query", "http_fetch"}
        assert all(e["category"] == "tool_pitfall" for e in entries)
        # 隔离内存模式（_MEMORY_MODE）下 append 不写 tenant 字段，
        # tenant 只在 PG/JSONL 后端由 _effective_tenant 附加；此处只校验内容字段。


def test_recall_filters_by_tool(env):
    get_settings().pitfall_memory_enabled = True
    with long_term.isolated_memory():
        record_tool_failure("sql_query", "no such table")
        record_tool_failure("http_fetch", "timeout")
        # 直接用 _MEMORY_STORE 喂 recall（recent_lessons 走 PG/JSONL 通道，
        # 隔离模式下会回退到 _load → _MEMORY_STORE）
        all_hits = recall_pitfalls(limit=10)
        assert {h["tool"] for h in all_hits} >= {"sql_query", "http_fetch"}
        sql_only = recall_pitfalls(tool="sql_query", limit=10)
        assert all(h["tool"] == "sql_query" for h in sql_only)


def test_record_fail_open(monkeypatch):
    """long_term.append 抛异常 → record_tool_failure 返回 None，不向外抛。"""
    get_settings().pitfall_memory_enabled = True
    monkeypatch.setattr(long_term, "append",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with long_term.isolated_memory():
        assert record_tool_failure("sql_query", "boom") is None


def test_recall_returns_empty_when_disabled(env):
    """开关关闭时 recall 仍可读（召回通道始终开放，读不写）。"""
    with long_term.isolated_memory():
        # 未写入任何 pitfall，recall 返回空列表（fail-open，不抛异常）
        assert recall_pitfalls() == []
