"""P1-1 frozen replay：零网络 / 零 key / 字节级复现 / 缺 fixture 即拒绝。

网络用 monkeypatch 把 ``socket.socket`` 和 ``socket.create_connection``
改成直接抛错来“证明已断”，任何意外连接都会让测试失败而不是超时。
MANIFEST 缺失、块缺失、sha256 漂移都必须抛 ``FrozenFixtureError``，
**绝不回退到 MockLLM 伪造答案**。
"""
from __future__ import annotations

import json
import shutil
import socket
from pathlib import Path

import pytest

from app.eval import frozen
from app.eval.frozen import FrozenFixtureError
from app.eval.runner import evaluate

FIXTURE_ROOT = Path("tests/fixtures/eval_frozen")
FROZEN_BASELINE = Path("tests/fixtures/eval_frozen_baseline.json")


@pytest.fixture()
def dead_network(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("frozen 模式下发生了网络访问")

    monkeypatch.setattr(socket, "socket", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("MOCK_LLM", "true")


def _fingerprint(report):
    """字节级指纹：去掉墙钟耗时，其余确定性字段全量比较。"""
    keys = ("case_id", "status", "assertions_ok", "findings", "tool_calls",
            "tool_sequence", "executed_sql", "numeric_claims", "traced_claims",
            "failed_assertions", "pii_missed", "judge_score", "claims_detail")
    cases = [{k: c.get(k) for k in keys} for c in report["cases_detail"]]
    metrics = {k: v for k, v in report["metrics"].items() if k != "avg_duration_s"}
    return json.dumps({"metrics": metrics, "cases": cases}, sort_keys=True)


def test_frozen_runs_with_dead_network(dead_network):
    rep = evaluate("frozen", frozen_dir=FIXTURE_ROOT, response_cache=False)
    assert rep["mode"] == "frozen"
    assert rep["metrics"]["scored_cases"] == 20
    assert rep["metrics"]["tokens_total"] == 0          # 零成本：没有真后端调用
    # 回放不会降级成伪造答案：状态只能是正常终态
    assert {c["status"] for c in rep["cases_detail"]} <= {
        "FINISH", "CLARIFY_OK", "CLARIFY"}


def test_frozen_is_byte_identical(dead_network):
    # session_id 由 case_id 确定性派生，两次运行必须得到完全一致的报告
    a = evaluate("frozen", frozen_dir=FIXTURE_ROOT, response_cache=False)
    b = evaluate("frozen", frozen_dir=FIXTURE_ROOT, response_cache=False)
    assert _fingerprint(a) == _fingerprint(b)


def test_missing_dir_refuses(dead_network, tmp_path):
    with pytest.raises(FrozenFixtureError):
        evaluate("frozen", frozen_dir=tmp_path / "does-not-exist")


def test_missing_manifest_refuses(dead_network, tmp_path):
    root = tmp_path / "fx"
    shutil.copytree(FIXTURE_ROOT, root)
    (root / frozen.MANIFEST_NAME).unlink()
    with pytest.raises(FrozenFixtureError):
        evaluate("frozen", frozen_dir=root)


def test_sha_drift_refuses(dead_network, tmp_path):
    root = tmp_path / "fx"
    shutil.copytree(FIXTURE_ROOT, root)
    block = next((root / "q_revenue_diag").glob("*.json"))
    block.write_text(block.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(FrozenFixtureError):
        evaluate("frozen", frozen_dir=root)


def test_missing_block_refuses(dead_network, tmp_path):
    root = tmp_path / "fx"
    shutil.copytree(FIXTURE_ROOT, root)
    block = next((root / "q_revenue_diag").glob("*.json"))
    block.unlink()
    with pytest.raises(FrozenFixtureError):
        evaluate("frozen", frozen_dir=root)


def test_recorded_baseline_matches_frozen_run(dead_network):
    """提交的 baseline 就是 frozen 实跑结果：compare 必须 PASS。"""
    from app.eval.baseline import compare, load_baseline

    rep = evaluate("frozen", frozen_dir=FIXTURE_ROOT, response_cache=False)
    res = compare(rep, load_baseline(FROZEN_BASELINE))
    assert res.verdict == "PASS", res.reasons + res.warnings
