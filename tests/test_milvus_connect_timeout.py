"""Milvus 连接超时（卡死根因回归）。

**真实事故**：eval 单条 `q_revenue_diag` 在 `context` 节点后静默卡死 13+ 分钟，
CPU 不动、无 traceback、无到 LLM 端点的连接。根因是
``app/infrastructure/vectorstore/milvus.py`` 的 ``MilvusClient(uri=...)``——
当 Milvus Lite 目录锁被**另一个进程**（如常驻 uvicorn）持有时，pymilvus 默认
``filelock(timeout=-1)`` 会**无限阻塞**且不抛异常，于是回退 SQLite 永远走不到。

本文件钉住修复后的契约：
1. 连接超时必须在**预算内返回**（不无限阻塞），并留痕（铁律 3：静默降级禁止）。
2. TTL 内失败缓存：不反复撞锁。
"""
from __future__ import annotations

import logging
import threading
import time

import pytest

from app.config import get_settings
from app.infrastructure.vectorstore import milvus as milvus_mod


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("MILVUS_LITE_PATH", "MILVUS_URI", "MILVUS_HOST"):
        monkeypatch.setenv(k, "")
    monkeypatch.setenv("MILVUS_URI", "http://127.0.0.1:1")  # 必连不上
    monkeypatch.setenv("MILVUS_CONNECT_TIMEOUT_S", "0.5")
    monkeypatch.setenv("MILVUS_FAIL_TTL_S", "30")
    get_settings.cache_clear()
    milvus_mod.reset_milvus_state()
    yield
    get_settings.cache_clear()
    milvus_mod.reset_milvus_state()


def test_connect_does_not_block_forever_when_client_hangs(monkeypatch, caplog):
    """MilvusClient 无限阻塞时，get_client 必须在预算内返回 None 并留痕。"""

    # 让 _connect_with_budget 内部的 MilvusClient 模拟"无限阻塞"（锁等待）：
    # 直接 monkeypatch 掉 _connect_with_budget，制造一个挂住的调用即可。
    # 这里不真连 Milvus，避免依赖；重点验证 get_client 的失败缓存 + 留痕。
    called = {"n": 0}
    original = milvus_mod._connect_with_budget

    def _hanging(uri: str, timeout_s: float):
        called["n"] += 1
        # 模拟 pymilvus 文件锁无限等待：join(timeout) 会超时，线程仍活着。
        ev = threading.Event()

        def _wait():
            ev.wait()  # 永不 set

        t = threading.Thread(target=_wait, daemon=True)
        t.start()
        t.join(timeout_s)
        raise TimeoutError(f"Milvus 连接超时（{timeout_s:.1f}s）")

    monkeypatch.setattr(milvus_mod, "_connect_with_budget", _hanging)

    with caplog.at_level(logging.WARNING, logger="da.vectorstore.milvus"):
        start = time.monotonic()
        client = milvus_mod.get_client()
        elapsed = time.monotonic() - start

    assert client is None
    assert elapsed < 3.0, f"连接必须快速返回，实际 {elapsed:.2f}s（否则仍会卡死）"
    assert milvus_mod.milvus_last_error() is not None, "超时必须留痕（静默降级禁止）"
    assert caplog.records, "超时必须留下日志"
    # TTL 内第二次调用直接走缓存，不再撞锁
    milvus_mod.get_client()
    assert called["n"] == 1, "TTL 内失败缓存应避免重复撞锁"

    # 恢复原实现供后续用例
    monkeypatch.setattr(milvus_mod, "_connect_with_budget", original)


def test_timeout_sets_fail_cache_and_expires(monkeypatch):
    """失败缓存 TTL 生效：到期后可重试。"""
    milvus_mod._state["fail_until"] = time.monotonic() - 1  # 已过期
    milvus_mod._state["last_error"] = None
    # 过期后再次调用应重新走连接（会失败并重新设 TTL）
    client = milvus_mod.get_client()
    assert client is None
    assert milvus_mod._state["fail_until"] is not None
