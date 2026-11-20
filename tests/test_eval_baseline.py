"""P1-1：baseline compare() 语义单测（PASS / WARN / BLOCK + 分母陷阱）。

种子回归在 ``tests/test_eval_gate_seeds.py``；这里只测规则本身：
显著下降才 BLOCK、CI 跨零只 WARN、分母不足只 WARN。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.eval.baseline import (
    BOOTSTRAP_SEED,
    MIN_NUMERIC_CLAIMS,
    _baseline_from_report,
    compare,
    load_baseline,
    paired_bootstrap_ci,
    save_baseline,
)

FROZEN_BASELINE = "tests/fixtures/eval_frozen_baseline.json"
CONTENT_FAIL = "输出格式: 结论未按要求给出"


def _case(cid="c1", **kw):
    d = {
        "case_id": cid,
        "status": "FINISH",
        "assertions_ok": True,
        "failed_assertions": [],
        "findings": 2,
        "findings_declared": 2,
        "numeric_claims": 2,
        "traced_claims": 2,
        "ungrounded_numbers": [],
        "tool_calls": 2,
        "tool_fail": 0,
        "tool_skipped": 0,
        "cost_usd": 0.002,
        "duration_s": 1.0,
        "judge_score": 0.8,
        "tool_sequence": ["schema_search", "sql_query", "sql_query"],
        "executed_sql": ["SELECT region, SUM(revenue) FROM orders GROUP BY region"],
        "claims_detail": [{"value": "10", "sql_ids": ["step_1"]},
                          {"value": "20", "sql_ids": ["step_1"]}],
    }
    d.update(kw)
    return d


def _report(cases, **metrics):
    m = {"pass_rate": 1.0, "judge_avg_score": 0.8,
         "numeric_claims_total": sum(c["numeric_claims"] for c in cases),
         "traced_claims_total": sum(c["traced_claims"] for c in cases),
         "traceability_rate": 1.0}
    m.update(metrics)
    return {"mode": "frozen", "cases": len(cases), "metrics": m,
            "cases_detail": cases}


def _bl(n=5):
    return _baseline_from_report(_report([_case(f"c{i}") for i in range(n)],
                                         numeric_claims_total=max(10 * n, 10)))


def test_roundtrip_save_load(tmp_path):
    rep = _report([_case("q_revenue_diag"), _case("q_region_top")])
    p = save_baseline(rep, tmp_path / "bl.json")
    bl = load_baseline(p)
    assert set(bl.cases) == {"q_revenue_diag", "q_region_top"}
    assert bl.cases["q_revenue_diag"].duplicate_tools == ["sql_query"]
    assert all(not s.startswith("dup:") for s in bl.cases["q_revenue_diag"].tool_sequence)
    assert bl.cases["q_revenue_diag"].executed_sql
    p2 = save_baseline(rep, tmp_path / "bl2.json")
    assert p.read_bytes() == p2.read_bytes()


def test_load_missing_refuses(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_baseline(tmp_path / "nope.json")


def test_pass_when_identical():
    bl = _bl()
    res = compare(_report([_case(f"c{i}") for i in range(5)], numeric_claims_total=50), bl)
    assert res.verdict == "PASS"
    assert res.reasons == [] and res.warnings == []
    assert res.mean_assert_delta == 0.0
    assert set(res.per_case_delta) == {f"c{i}" for i in range(5)}


def test_block_on_new_invariant_failure():
    bl = _bl()
    cases = [_case(f"c{i}") for i in range(5)]
    cases[2] = _case("c2", assertions_ok=False,
                     failed_assertions=["溯源: 数值结论缺 sql_id 可解析"])
    res = compare(_report(cases), bl)
    assert res.verdict == "BLOCK"
    assert any("c2" in r and "溯源" in r for r in res.new_invariant_failures)


def test_block_on_cost_hard_limit():
    bl = _bl()
    cases = [_case(f"c{i}") for i in range(5)]
    cases[0]["cost_usd"] = 0.012            # 单用例 6x，超 3x 硬限
    res = compare(_report(cases), bl)
    assert res.verdict == "BLOCK"
    assert any("成本" in r for r in res.reasons)
    assert res.transport_stats["per_case"]["c0"]["cost_ratio"] == 6.0
    assert res.transport_stats["cost"]["ratio"] == 2.0


def test_warn_on_cost_soft_band():
    bl = _bl()
    cases = [_case(f"c{i}") for i in range(5)]
    cases[0]["cost_usd"] = 0.0035           # 1.75x，软区间
    res = compare(_report(cases), bl)
    assert res.verdict == "WARN"
    assert any("软区间" in w for w in res.warnings)


def test_duration_hard_limit_only_warns():
    """时延超硬限 → **WARN，不 BLOCK**。

    设计依据：时延不是机器无关量。基线的 duration_s 是混合精度（真实计时
    ~1.4s 与占位值 0.01s 并存），CI/共享机器比录制机慢 3~6 倍。任何倍数/绝对值
    阈值都会要么误报跨机器噪声、要么漏掉真实变慢；而门禁一旦误报就会被绕过。
    成本（token 数）机器无关，仍按硬限 BLOCK —— 见 test_block_on_cost_hard_limit。
    """
    bl = _bl()
    cases = [_case(f"c{i}") for i in range(5)]
    cases[0]["duration_s"] = 7.0            # 相对基线显著变慢
    cases[0]["duration_multiplier"] = 7.0
    res = compare(_report(cases), bl)
    assert res.verdict == "WARN", res.reasons + res.warnings
    assert res.reasons == [], res.reasons
    assert any("时延" in w for w in res.warnings), res.warnings


def test_mean_drop_ci_not_crossing_zero_blocks():
    """20 条中 18 条转红：均值大降且 95% CI 上界 < 0 → BLOCK。"""
    bl = _bl(20)
    cases = [_case(f"c{i}") for i in range(20)]
    for i in range(18):
        cases[i] = _case(f"c{i}", assertions_ok=False,
                         failed_assertions=[CONTENT_FAIL])
    res = compare(_report(cases), bl)
    assert res.verdict == "BLOCK"
    assert res.mean_assert_delta is not None and res.mean_assert_delta <= -0.9
    assert res.mean_assert_ci is not None and res.mean_assert_ci[1] < 0
    assert any("显著下降" in r for r in res.reasons)
    assert all(CONTENT_FAIL not in r for r in res.reasons)


def test_mean_drop_ci_crossing_zero_only_warns():
    bl = _bl(20)
    cases = [_case(f"c{i}") for i in range(20)]
    cases[0] = _case("c0", assertions_ok=False, failed_assertions=[CONTENT_FAIL])
    res = compare(_report(cases), bl)
    assert res.verdict == "WARN", res.reasons
    assert res.mean_assert_delta == pytest.approx(-0.05)
    assert res.mean_assert_ci is not None
    assert res.mean_assert_ci[0] <= 0 <= res.mean_assert_ci[1]
    assert any("跨零" in w for w in res.warnings)


def test_small_denominator_only_warns():
    """只有 1~3 条数值 claim 时，溯源率变化只能 WARN，不能 BLOCK。"""
    rep = _report([_case("c0", numeric_claims=2, traced_claims=1),
                   _case("c1", numeric_claims=1, traced_claims=0)],
                  numeric_claims_total=3, traced_claims_total=1,
                  traceability_rate=0.333, judge_avg_score=0.8)
    bl = _baseline_from_report(_report(
        [_case("c0", numeric_claims=2, traced_claims=2),
         _case("c1", numeric_claims=2, traced_claims=2)],
        numeric_claims_total=4, traced_claims_total=4, traceability_rate=1.0))
    res = compare(rep, bl, min_numeric_claims=MIN_NUMERIC_CLAIMS)
    assert res.verdict == "WARN", res.reasons
    assert res.reasons == []
    assert res.denominator_warnings
    assert any("分母不足" in w for w in res.warnings)


def test_bootstrap_is_deterministic_and_ci_shape():
    deltas = [(-1) ** i * (0.5 if i % 3 == 0 else -0.2) for i in range(15)]
    a = paired_bootstrap_ci(deltas)
    b = paired_bootstrap_ci(deltas, seed=BOOTSTRAP_SEED)
    assert a == b
    assert a[0] <= a[1]
    empty = paired_bootstrap_ci([])
    assert empty[0] != empty[0]        # nan


def test_skipped_in_baseline_is_not_a_regression():
    bl = _bl()
    bl.cases["skipme"] = copy.deepcopy(bl.cases["c0"])
    bl.cases["skipme"].status = "SKIPPED"
    res = compare(_report([_case(f"c{i}") for i in range(5)]), bl)
    assert res.verdict == "PASS"


def test_missing_case_blocks():
    bl = _bl()
    res = compare(_report([_case(f"c{i}") for i in range(4)]), bl)
    assert res.verdict == "BLOCK"
    assert any("c4" in r for r in res.reasons)


def test_frozen_baseline_compares_cleanly():
    bl = load_baseline(FROZEN_BASELINE)
    raw = json.loads(Path(FROZEN_BASELINE).read_text(encoding="utf-8"))
    report = {"mode": "frozen", "cases": len(raw["cases"]), "metrics": raw["metrics"],
              "cases_detail": [dict(c, case_id=cid) for cid, c in raw["cases"].items()]}
    res = compare(report, bl)
    assert res.verdict == "PASS", res.reasons + res.warnings
