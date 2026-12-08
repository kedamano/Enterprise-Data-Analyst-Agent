"""CONVERSE/01 对话快路径：身份/寒暄/超范围问题零工具、零 SQL、零 LLM。

动因：真实 eval 里「你是谁」会跑完整 6 节点重链（约 177s，调用
schema_search + sql_query，最终输出一份"数据分析报告"），既浪费成本又
答非所问。修法：在驱动函数最顶部做确定性整句检测，命中即走轻终端终态，
不读/不写任何缓存，保证旧缓存里的重链结果不会遮蔽快路径。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.graph import run_analysis, _stream_analysis_inner
from app.core.agents.data_analyst.modes import (
    CONVERSATION,
    conversation_report,
    detect_mode,
    is_conversation_query,
)
from app.core.agents.data_analyst.response_cache import get_cached, put_cached
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm


def _sql_of(state) -> list[str]:
    """从 tool_results 派生实际执行过的 SQL（与 eval runner 同口径）。"""
    out: list[str] = []
    for r in getattr(state, "tool_results", []) or []:
        sql = (getattr(r, "input", None) or {}).get("sql")
        if sql and str(sql).strip():
            out.append(str(sql))
    return out


@pytest.fixture
def converse_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    monkeypatch.setenv("REDIS_URL", "")
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()
    yield
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


@pytest.mark.parametrize(
    "q",
    ["你是谁", "你是谁？", "你叫什么名字", "你能做什么", "你好", "您好",
     "hello", "谢谢", "讲个笑话", "1+1等于几", "推荐一部电影"],
)
def test_is_conversation_query_hits(q):
    assert is_conversation_query(q) is True


@pytest.mark.parametrize(
    "q",
    [
        "你是谁负责营收分析",
        "你好，帮我看下本月营收",
        "你能做什么数据分析",
        "查询上季度华东区域营收",
        "",
        "你是谁，请结合上月销售数据介绍",
    ],
)
def test_is_conversation_query_rejects_business(q):
    assert is_conversation_query(q) is False


def test_detect_mode_wires_conversation_first():
    assert detect_mode("你是谁") == CONVERSATION
    assert detect_mode("讲个笑话") == CONVERSATION
    assert detect_mode("查询上季度营收") != CONVERSATION


def test_conversation_report_content():
    identity = conversation_report("你是谁")
    assert "企业数据分析" in identity
    assert "数据分析报告" not in identity
    offscope = conversation_report("讲个笑话")
    assert "数据分析" in offscope
    greeting = conversation_report("你好")
    assert "你好" in greeting


def test_run_analysis_conversation_fast_path(converse_env):
    state = run_analysis(session_id="c_conv_sync", user_query="你是谁")
    assert state.status == "FINISH"
    assert state.metadata.get("conversation_fast_path") is True
    assert state.tool_results == []
    assert _sql_of(state) == []
    assert "企业数据分析" in (state.report or "")
    assert "数据分析报告" not in (state.report or "")


def test_conversation_bypasses_response_cache(converse_env):
    put_cached("c_conv_stale", "你是谁",
               type("S", (), {"status": "FINISH", "report": "旧的重链报告",
                              "metadata": {}})(), "FULL")
    state = run_analysis(session_id="c_conv_stale", user_query="你是谁")
    assert state.metadata.get("conversation_fast_path") is True
    assert "旧的重链报告" not in (state.report or "")
    cached = get_cached("c_conv_stale", "你是谁")
    assert cached is None


def test_stream_analysis_conversation_frames(converse_env):
    frames = list(_stream_analysis_inner(
        session_id="c_conv_stream", user_query="讲个笑话",
    ))
    statuses = [f.status for f in frames]
    assert statuses[0] == "INIT"
    assert statuses[-1] == "FINISH"
    final = frames[-1]
    assert final.metadata.get("conversation_fast_path") is True
    assert final.tool_results == []
    assert _sql_of(final) == []
    assert "数据分析" in (final.report or "")
