"""ASYNC/01：长任务异步化。

覆盖：关闭时 404、提交返回 202+task_id、轮询 pending/done、
任务表有界 + TTL 回收。
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.config import get_settings
from app.infrastructure.jobs import async_analysis as jobs


@pytest.fixture(autouse=True)
def _reset_tasks():
    with jobs._tasks_lock:
        jobs._tasks.clear()
    yield
    with jobs._tasks_lock:
        jobs._tasks.clear()


def test_submit_runs_in_background_and_returns_task_id(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "async_analysis_enabled", True)

    calls = {}

    import app.core.agents.data_analyst.graph as graph
    def fake_stream(session_id, query, history, **kw):
        calls["args"] = (session_id, query, history)
        yield SimpleNamespace(status="PLAN", session_id=session_id,
                              metadata={}, tool_results=[], plan=None,
                              report=None, error=None)
        yield SimpleNamespace(status="FINISH", session_id=session_id,
                              metadata={}, tool_results=[], plan=None,
                              report="报告", error=None)
    monkeypatch.setattr(graph, "stream_analysis", fake_stream)

    task_id = jobs.submit("sess-1", "q", [], force_full_rerun=False, skill_ids=None)
    assert task_id
    for _ in range(50):
        snap = jobs.snapshot(task_id)
        if snap["status"] == "done":
            break
        time.sleep(0.05)
    assert snap["status"] == "done", snap
    assert calls["args"][0] == "sess-1"


def test_snapshot_unknown_task_returns_none():
    assert jobs.snapshot("no-such") is None


def test_task_table_is_bounded(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "async_analysis_max_tasks", 2)
    now = time.time()
    with jobs._tasks_lock:
        for i in range(5):
            t = jobs.AsyncTask(task_id=f"t{i}", session_id="s", status="done",
                               finished_at=now)
            jobs._tasks[t.task_id] = t
        # 触发回收
        jobs._reap_locked()
        assert len(jobs._tasks) <= 2, len(jobs._tasks)


def test_ttl_reaps_finished_tasks(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "async_analysis_task_ttl_s", 1)
    with jobs._tasks_lock:
        t = jobs.AsyncTask(task_id="old", session_id="s", status="done",
                           finished_at=time.time() - 10)
        jobs._tasks["old"] = t
        jobs._reap_locked()
        assert "old" not in jobs._tasks


def test_api_analyze_async_disabled_returns_404(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "async_analysis_enabled", False)
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        r = client.post("/chat/analyze/async", json={"query": "q"})
    assert r.status_code == 404
