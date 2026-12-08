"""ASYNC/02：进度可观测 + 协作式取消。

覆盖：_update_progress_locked 的节点进度映射与单调保护、EXECUTE 细化、
cancel 置位语义、snapshot 进度三字段、取消端点。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.infrastructure.jobs import async_analysis as jobs


@pytest.fixture(autouse=True)
def _reset_tasks():
    with jobs._tasks_lock:
        jobs._tasks.clear()
    yield
    with jobs._tasks_lock:
        jobs._tasks.clear()


def _mk_task():
    t = jobs.AsyncTask(task_id="t", session_id="s")
    return t


def _state(status, *, steps=None, done_ids=None):
    plan = None
    if steps is not None:
        plan = SimpleNamespace(steps=[SimpleNamespace(id=sid) for sid in steps])
    results = [SimpleNamespace(step_id=sid) for sid in (done_ids or [])]
    return SimpleNamespace(status=status, metadata={}, plan=plan,
                           tool_results=results)


def test_progress_maps_each_node():
    t = _mk_task()
    seq = ["INIT", "UNDERSTAND", "PLAN", "ANALYZE", "REFLECT", "REPORT", "FINISH"]
    prev = -1.0
    for st in seq:
        jobs._update_progress_locked(t, _state(st))
        assert t.progress >= prev
        prev = t.progress
    assert t.progress == 1.0
    assert t.stage == "done"


def test_progress_never_regresses():
    t = _mk_task()
    jobs._update_progress_locked(t, _state("REFLECT"))
    high = t.progress
    # replan 等低阶帧不应把进度拉回去
    jobs._update_progress_locked(t, _state("PLAN"))
    assert t.progress == high


def test_executor_progress_refines_by_done_steps():
    t = _mk_task()
    st = _state("EXECUTE", steps=["a", "b", "c", "d"], done_ids=["a", "b"])
    jobs._update_progress_locked(t, st)
    assert t.stage == "executor"
    assert t.message == "executor 2/4"
    # EXECUTE 起点不高于 0.6 映射值，且落在 0.45~0.70 细化带
    assert 0.45 <= t.progress <= 0.70


def test_cancel_sets_flag_and_ignores_terminal():
    t = _mk_task()
    with jobs._tasks_lock:
        jobs._tasks["t"] = t
    t.status = "running"
    assert jobs.cancel("t") is True
    assert t.cancel_event.is_set()
    # 已结束任务：cancel 不再置位、但报告存在
    t2 = jobs.AsyncTask(task_id="t2", session_id="s", status="done")
    with jobs._tasks_lock:
        jobs._tasks["t2"] = t2
    assert jobs.cancel("t2") is True
    assert not t2.cancel_event.is_set()
    assert jobs.cancel("no-such") is False


def test_snapshot_includes_progress_fields():
    t = jobs.AsyncTask(task_id="t", session_id="s", status="running")
    with jobs._tasks_lock:
        jobs._tasks["t"] = t
    jobs._update_progress_locked(t, _state("ANALYZE"))
    snap = jobs.snapshot("t")
    assert snap["progress"] > 0
    assert snap["stage"] == "analyst"
    assert snap["message"]


def test_cancel_endpoint(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "async_analysis_enabled", True)
    t = jobs.AsyncTask(task_id="tc", session_id="s", status="running")
    with jobs._tasks_lock:
        jobs._tasks["tc"] = t
    # AUTH 关闭（匿名）时 _assert_session_access 直接放行
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        r = client.post("/api/v1/chat/analyze/task/tc/cancel")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelling"
    assert t.cancel_event.is_set()
