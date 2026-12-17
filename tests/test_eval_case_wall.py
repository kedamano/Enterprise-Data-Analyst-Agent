"""EVAL-CASE-WALL/01：单用例墙钟熔断。

慢模型下一条 case 卡住会把整次评测拖死（实测第二个 requires_real 用例在
planner 阶段 114s 后不再收敛）。本文件钉住：
1. 超时 → 返回 TIMEOUT，且不计分、不进真实基线；
2. 正常路径透传 evaluate_case 结果；
3. TIMEOUT 在门禁层否决（证据不完整，同降级）。
"""
from __future__ import annotations

import time

from app.eval import runner as r
from app.eval.golden import GoldenCase


def test_case_wall_timeout_returns_timeout(monkeypatch):
    """超时 → TIMEOUT，不抛异常，不带走整跑。"""

    def _slow(*a, **k):
        time.sleep(5)
        raise AssertionError("不应到达：超时后线程被放弃")

    monkeypatch.setattr(r, "evaluate_case", _slow)
    case = GoldenCase(id="wall_timeout", query="q")
    out = r._run_case_with_wall(case, "mock", "s", None, None, None,
                                deadline_s=0.2)
    assert out.status == "TIMEOUT"
    assert out.assertions_ok is False
    assert "墙钟熔断" in out.error
    assert out.case_id == "wall_timeout"


def test_case_wall_normal_passthrough(monkeypatch):
    """未超时 → 透传 evaluate_case 的结果。"""

    def _ok(*a, **k):
        return r.CaseOutcome(case_id="wall_ok", status="FINISH", assertions_ok=True)

    monkeypatch.setattr(r, "evaluate_case", _ok)
    out = r._run_case_with_wall(GoldenCase(id="wall_ok", query="q"),
                                "mock", "s", None, None, None, deadline_s=5)
    assert out.status == "FINISH"
    assert out.assertions_ok is True


def test_case_wall_disabled_returns_sync(monkeypatch):
    """deadline<=0 → 关闭熔断，退回同步 evaluate_case。"""

    def _ok(*a, **k):
        return r.CaseOutcome(case_id="wall_off", status="FINISH", assertions_ok=True)

    monkeypatch.setattr(r, "evaluate_case", _ok)
    out = r._run_case_with_wall(GoldenCase(id="wall_off", query="q"),
                                "mock", "s", None, None, None, deadline_s=0)
    assert out.status == "FINISH"


def test_timeout_excluded_from_scored_and_vetoes_gate(monkeypatch):
    """evaluate 里 TIMEOUT 不计分；门禁 evidence 否决（同降级）。"""
    cases = (GoldenCase(id="t", query="q"),)
    monkeypatch.setattr(r, "GOLDEN", cases)

    def _slow(*a, **k):
        time.sleep(5)
        raise AssertionError("不应到达")

    monkeypatch.setattr(r, "evaluate_case", _slow)
    # 直接调 _run_case_with_wall 的调用方语义：用极短 deadline 强制超时
    out = r._run_case_with_wall(cases[0], "mock", "s", None, None, None,
                                deadline_s=0.1)
    assert out.status == "TIMEOUT"
    # 门禁层：超时视为证据不完整，两种模式都否决
    m = {"hallucination_rate": None, "numeric_claims_total": 0,
         "traced_claims_total": 0, "skipped_requires_real": 0,
         "degraded_excluded": 0, "timed_out_excluded": 1}
    gates = r.compute_gates(m, 0, mode="mock")
    assert gates["evidence"]["timed_out"] == 1
    assert gates["passed"] is False
