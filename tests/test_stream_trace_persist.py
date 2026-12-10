"""TRACE/02 回归：SSE 流式路径必须落盘 trace（spans > 0）。

背景（真实缺陷，由真实 LLM 评测暴露：``data/traces/{run_id}.jsonl`` 缺失、
``spans=0``）：

Starlette 的 ``StreamingResponse`` → ``iterate_in_threadpool`` → ``anyio.to_thread.run_sync``
会**每次 ``next()`` 都在"调用方 context 的一份新拷贝"里**执行生成器。于是
``trace_run.__enter__`` 写在 ``_current_tracer`` 上的 tracer，只在"第一次 ``next()``
的那个拷贝"里可见；首个 yield 之后，``@trace`` 装饰器读 ``_current_tracer.get()``
拿到 ``None`` → 退化为自建 ``Tracer(persist=False)`` → span 只进内存 ``_RECENT``，
``trace_run.__exit__`` 时 ``persist()`` 因 ``spans`` 为空直接返回 → trace 文件永不生成。

更阴险的是：自建 tracer 会从 ``args[0].session_id`` 取到同一个 run_id，
日志里的 run_id 看起来完全正常，**掩盖**了 tracer 已经丢了这件事。

修法（``graph.stream_analysis``）：用同一个 ``contextvars.Context`` 对象反复
``ctx.run(next, inner)`` 驱动内层生成器，让 tracer 跨 yield 边界持续可见。

本文件把契约固化：无论消费方是同步 ``list()``、跨线程 SSE 模拟、还是中途断连，
trace 都必须落盘且 spans > 0。
"""
from __future__ import annotations

import contextvars
import json

import pytest

from app.config import get_settings
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm


@pytest.fixture
def stream_env(monkeypatch, tmp_path):
    """确定性离线环境：MOCK_LLM + 独立 trace/checkpoint 目录（不污染 data/）。"""
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()

    from app.infrastructure.observability import tracing as tr

    monkeypatch.setattr(tr, "_DEFAULT_DIR", tmp_path / "traces")
    yield tmp_path
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def _drain_like_sse(gen) -> list:
    """模拟 Starlette ``iterate_in_threadpool``：每次 ``next()`` 都在 context 的新拷贝里跑。

    这正是让 tracer 丢失的元凶：``anyio.to_thread.run_sync`` 会把调用方 context
    拷一份交给 worker 线程，生成器体内设的 contextvar 在那一份拷贝里，
    下一次 ``next()`` 换到另一份拷贝 → 读不到。
    """
    out = []
    while True:
        ctx = contextvars.copy_context()
        try:
            snap = ctx.run(next, gen)
        except StopIteration:
            break
        out.append(snap)
    return out


def _spans(tmp_path, run_id: str) -> list[dict]:
    target = tmp_path / "traces" / f"{run_id}.jsonl"
    assert target.exists(), (
        f"流式跑完后必须落盘 trace，实际目录内容: "
        f"{sorted(p.name for p in (tmp_path / 'traces').glob('*')) if (tmp_path / 'traces').exists() else '目录不存在'}"
    )
    lines = [json.loads(x) for x in target.read_text(encoding="utf-8").splitlines() if x.strip()]
    return lines[:-1]  # 最后一行是 summary


# --------------------------------------------------------------------------- #
# 1. 核心回归：SSE 式（每次 next 都换 context 拷贝）消费仍要落盘
# --------------------------------------------------------------------------- #
def test_sse_style_consumption_persists_trace(stream_env):
    """SSE 式消费下 trace 必须落盘且 spans > 0（此前恒为 0 / 文件缺失）。"""
    from app.core.agents.data_analyst.graph import stream_analysis

    run_id = "trace_sse_abc"
    gen = stream_analysis(run_id, "分析最近营收变化的原因，按地区维度下钻")
    snaps = _drain_like_sse(gen)
    assert snaps, "流式应至少产出一个快照"

    spans = _spans(stream_env, run_id)
    assert spans, "trace 里必须有 span（此前 SSE 路径恒为空 → 无法归因耗时）"
    stages = [s.get("stage") for s in spans]
    assert "context" in stages, f"应有 context span，实际: {stages}"
    assert "planner" in stages, f"应有 planner span，实际: {stages}"


# --------------------------------------------------------------------------- #
# 2. 同步消费不退化（原本就正常，回归保护）
# --------------------------------------------------------------------------- #
def test_plain_consumption_still_persists_trace(stream_env):
    from app.core.agents.data_analyst.graph import stream_analysis

    run_id = "trace_sync_abc"
    list(stream_analysis(run_id, "分析各区域营收"))
    spans = _spans(stream_env, run_id)
    assert spans


# --------------------------------------------------------------------------- #
# 3. 客户端中途断连（GeneratorExit）也要落盘
# --------------------------------------------------------------------------- #
def test_client_disconnect_still_persists_trace(stream_env):
    """断连时 inner 生成器被 close → trace_run.__exit__ 仍要 persist。

    先推进到 INIT 之后（已开过 context/planner span），再模拟客户端断连，
    断言已发生的 span 不因断连而丢。
    """
    from app.core.agents.data_analyst.graph import stream_analysis

    run_id = "trace_disc_abc"
    gen = stream_analysis(run_id, "分析最近营收变化的原因，按地区维度下钻")
    # SSE 式推进：每次 next 都换 context 拷贝
    for _ in range(4):
        ctx = contextvars.copy_context()
        try:
            snap = ctx.run(next, gen)
        except StopIteration:
            break
        assert snap is not None
        if snap.status != "INIT":
            break
    gen.close()

    spans = _spans(stream_env, run_id)
    assert spans, "断连路径同样必须落盘 trace（否则排障时完全无痕）"


# --------------------------------------------------------------------------- #
# 4. trace_run.__exit__ 的 reset 不再抛 "different Context"
# --------------------------------------------------------------------------- #
def test_tracer_reset_in_same_context(stream_env):
    """``trace_run.__exit__`` 必须在**同一 Context** 内 reset（否则抛 ValueError）。"""
    from app.infrastructure.observability import tracing as tr
    from app.infrastructure.observability.tracing import trace_run

    ctx = contextvars.copy_context()
    seen: dict = {}

    def _body():
        with trace_run(run_id="ctx_probe") as t:
            seen["inside"] = tr._current_tracer.get() is t
        seen["after"] = tr._current_tracer.get()

    ctx.run(_body)
    assert seen["inside"] is True, "with 块内必须能读到自己的 tracer"
    assert seen["after"] is None, "退出后 tracer 必须被 reset（否则后续运行串味）"

