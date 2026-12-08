"""HEALTH/01：budget.db 损坏必须可恢复 + 对外可观测。

此前 DB 损坏后所有读写都静默 fail-open 成 0，既无恢复也无信号 —— 限额看似
正常、实际彻底失效。回归契约：
  1. 启动时损坏 -> 自动隔离旧文件 + 重建空库（health= recovered）。
  2. 运行中损坏 -> 重建后写入恢复（health= recovered）。
  3. /health 暴露 budget_backend（ok / recovered / failed）。
"""
from __future__ import annotations

import os
import sqlite3

import pytest

from app.config import Settings
from app.infrastructure.budget import BudgetManager, reset_budget_manager


def _settings(**overrides) -> Settings:
    base = dict(
        budget_enabled=True,
        budget_per_session_tokens=50_000,
        budget_per_user_daily_tokens=200_000,
        budget_per_tenant_monthly_tokens=10_000_000,
        budget_overrun_policy="degrade",
        budget_degraded_model="gpt-3.5-turbo",
    )
    base.update(overrides)
    return Settings(**base)


@pytest.fixture(autouse=True)
def _reset():
    reset_budget_manager()
    yield
    reset_budget_manager()


def _corrupt(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"this is definitely not a sqlite database file" * 8)


def test_startup_corruption_rebuilds_and_reports_recovered(tmp_path):
    db = str(tmp_path / "budget.db")
    _corrupt(db)

    mgr = BudgetManager(settings=_settings(), db_path=db)

    assert mgr.health()["backend"] == "recovered"
    # 旧文件被隔离留证，不是直接删除
    quarantined = [f for f in os.listdir(tmp_path) if f.startswith("budget.db.corrupt.")]
    assert quarantined, "损坏文件应被隔离而非删除（便于取证）"
    # 重建后的库可正常写入与聚合
    mgr.record("sess-1", "u1", "t1", 100, 50, 0.01, stage="planner")
    mgr.flush()
    assert mgr._session_total("sess-1") == 150


def test_midrun_corruption_recovers_on_next_write(tmp_path):
    db = str(tmp_path / "budget.db")
    mgr = BudgetManager(settings=_settings(), db_path=db)
    assert mgr.health()["backend"] == "ok"
    mgr.record("sess-ok", "u1", "t1", 10, 5, 0.0)
    mgr.flush()

    # 直接把底层文件写坏，模拟磁盘/进程外损坏
    _corrupt(db)
    mgr.record("sess-bad", "u2", "t1", 200, 100, 0.02)
    mgr.flush()

    assert mgr.health()["backend"] == "recovered"
    assert mgr._session_total("sess-bad") == 300


def test_aggregation_corruption_returns_zero_and_recovers(tmp_path):
    db = str(tmp_path / "budget.db")
    mgr = BudgetManager(settings=_settings(), db_path=db)

    _corrupt(db)
    # 聚合路径损坏 -> fail-open 0，同时触发重建
    assert mgr.check_user_daily("u1").current == 0
    assert mgr.health()["backend"] == "recovered"


def test_health_endpoint_exposes_budget_backend(monkeypatch, tmp_path):
    db = str(tmp_path / "budget.db")
    _corrupt(db)
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("BUDGET_ENABLED", "true")
    monkeypatch.setenv("BUDGET_DB_PATH", db)
    # settings 是 lru_cache 单例：不显式 clear，get_settings() 仍返回旧实例，
    # /health 读到的是真实 budget.db（backend=ok），而不是这里损坏的临时库。
    from app.config import get_settings
    get_settings.cache_clear()
    from app.infrastructure.budget import get_budget_manager

    get_budget_manager()

    from fastapi.testclient import TestClient
    from app.main import app

    r = TestClient(app).get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["budget_backend"] == "recovered"
    # 兜底：恢复 settings，避免污染后续测试
    get_settings.cache_clear()


def test_disabled_budget_reports_disabled_backend(tmp_path):
    db = str(tmp_path / "budget.db")
    mgr = BudgetManager(settings=_settings(budget_enabled=False), db_path=db)
    assert mgr.health()["backend"] == "disabled"
