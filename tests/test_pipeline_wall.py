"""PIPELINE-WALL/01：整条流水线**墙钟总时长熔断**测试。

断在哪：``llm_hard_deadline_s`` 只管单次 LLM 调用，而真实卡死场景是"慢模型多轮
replan"——每轮都在单次超时内、但轮数 × 单轮叠加可到 26+ 分钟而无人叫停。本组测试
把 ``pipeline_wall_deadline_s`` 调到极小值，验证同步/流式驱动都会**提前收尾**并产出
best-effort 报告，而不是空转到 safety=10。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.graph import run_analysis, stream_analysis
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
    # 极小总闸：任何非零耗时都立刻超限（deadline=0.0001s）
    get_settings().pipeline_wall_deadline_s = 0.0001
    yield
    get_settings.cache_clear()
    get_settings().pipeline_wall_deadline_s = 900.0  # 恢复默认
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def test_wall_deadline_config_default():
    """默认 900s：远大于单次 llm_hard_deadline_s(600)，不会误杀正常路径。"""
    get_settings.cache_clear()
    s = get_settings()
    assert s.pipeline_wall_deadline_s == 900.0
    assert s.pipeline_wall_deadline_s > s.llm_hard_deadline_s


def test_sync_wall_deadline_triggers_early_finish(env):
    """同步驱动：超限即 FAILED + PIPELINE_WALL 前缀 + best-effort 报告，不空转。"""
    st = run_analysis("wall-sync", "分析营收趋势")
    assert st.status == "FAILED"
    assert "PIPELINE_WALL" in (st.error or "")


def test_stream_wall_deadline_triggers_early_finish(env):
    """流式驱动：与同步同一判定，最终帧为 FAILED + PIPELINE_WALL 前缀。"""
    frames = list(stream_analysis("wall-stream", "分析营收趋势"))
    assert frames, "流式至少产出一帧"
    last = frames[-1]
    assert last.status == "FAILED"
    assert "PIPELINE_WALL" in (last.error or "")


def test_wall_deadline_zero_disables(env):
    """deadline=0 关闭总闸：流水线正常跑到终态（不因墙钟提前失败）。"""
    get_settings().pipeline_wall_deadline_s = 0
    st = run_analysis("wall-off", "分析营收趋势")
    # 关闭总闸后不应出现 PIPELINE_WALL 错误（mock 下应正常完成或以其它原因结束）
    assert "PIPELINE_WALL" not in (st.error or "")
