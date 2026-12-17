"""EVAL-SNAPSHOT/01：增量快照契约。

慢模型下单条 case 可卡 20+ 分钟；整跑被中断时，已完成用例的结果必须能在
``EVAL_SNAPSHOT_DIR/progress.json`` 里找回，否则已花掉的真实 LLM 成本全部丢失。
"""
from __future__ import annotations

import json

import pytest

from app.config import get_settings
from app.eval import runner
from app.eval.golden import GoldenCase
from app.infrastructure.llm.router import reset_llm


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    get_settings.cache_clear()
    reset_llm()
    yield
    get_settings.cache_clear()
    reset_llm()


def test_progress_snapshot_written_per_case(monkeypatch, tmp_path):
    cases = [
        GoldenCase(id="snap_a", query="q1"),
        GoldenCase(id="snap_b", query="q2"),
    ]
    monkeypatch.setattr(runner, "GOLDEN", cases)
    monkeypatch.setenv("EVAL_SNAPSHOT_DIR", str(tmp_path))

    calls: list[str] = []

    def fake_eval(case, mode, sid, trace_dir=None, fixture_root=None, record_fixtures=None):
        calls.append(case.id)
        out = runner.CaseOutcome(case_id=case.id, status="FINISH")
        out.assertions_ok = True
        return out

    monkeypatch.setattr(runner, "evaluate_case", fake_eval)

    report = runner.evaluate("mock")
    assert calls == ["snap_a", "snap_b"]

    blob = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert [row["case_id"] for row in blob] == ["snap_a", "snap_b"]
    assert all(row["status"] == "FINISH" for row in blob)
    assert report["metrics"]["finish_rate"] == 1.0
    assert report["metrics"]["pass_rate"] == 1.0


def test_progress_snapshot_records_error_case(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "GOLDEN", [GoldenCase(id="snap_err", query="q")])
    monkeypatch.setenv("EVAL_SNAPSHOT_DIR", str(tmp_path))

    def boom(*a, **k):
        raise RuntimeError("model died")

    monkeypatch.setattr(runner, "evaluate_case", boom)
    runner.evaluate("mock")
    blob = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert blob[0]["status"] == "ERROR"
    assert "model died" in (blob[0]["error"] or "")
