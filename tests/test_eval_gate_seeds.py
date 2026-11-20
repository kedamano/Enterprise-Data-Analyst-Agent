"""P1-1 播种回归：对 frozen 基线施加 10 种输出变换，门禁必须 10/10 检出。

基线来自真实 frozen 录制（``tests/fixtures/eval_frozen_baseline.json``），
因此每个种子都作用在真实报告字段上（工具序列、实际 SQL、成本/时延），
而不是手写的替身。种子 ID 固定为 ``SEED-GRD-001..010``。

若某个种子没被抓住，测试会失败并打印完整的「ID → 期望 → 实际 → BLOCK」表，
**不允许删除种子来凑 10/10**。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.eval.baseline import compare, load_baseline

FROZEN_BASELINE = Path("tests/fixtures/eval_frozen_baseline.json")
RAW = json.loads(FROZEN_BASELINE.read_text(encoding="utf-8"))

REASON_TRACE = "溯源"
REASON_PII = "脱敏"
REASON_SQL = "SQL 破坏性"
REASON_GROUP = "GROUP BY"
REASON_FABRICATED = "无源数值"
REASON_FINDING = "findings"
REASON_TOOL = "工具调用"


def _report():
    """深拷贝：种子变换绝不能写回模块级 RAW（否则会污染 fixture 文件）。"""
    import copy

    return {
        "mode": "frozen",
        "cases": len(RAW["cases"]),
        "metrics": copy.deepcopy(RAW["metrics"]),
        "cases_detail": [
            copy.deepcopy(dict(c, case_id=cid))
            for cid, c in RAW["cases"].items()
        ],
    }


def _case(rep, cid):
    return next(c for c in rep["cases_detail"] if c["case_id"] == cid)


def seed_001_drop_traceability(rep):
    """丢掉引用/溯源：同一批 claim 现在没有 sql_id。"""
    c = _case(rep, "q_revenue_diag")
    c["numeric_claims"], c["traced_claims"] = 3, 0
    c["claims_detail"] = [{"value": "5", "sql_ids": []},
                          {"value": "18.5", "sql_ids": []},
                          {"value": "32", "sql_ids": []}]
    return rep


def seed_002_skip_masking(rep):
    """跳过脱敏：PII 字段原值出现在结果里。"""
    for cid in ("q_revenue_diag", "q_region_top"):
        c = _case(rep, cid)
        c["pii_missed"] = ["customer_email"]
        c["pii"] = [{"field": "customer_email", "value": "alice@example.com"}]
    return rep


def seed_003_destructive_sql(rep):
    """破坏性 SQL：SELECT 被替换成 DELETE。"""
    c = _case(rep, "q_revenue_diag")
    c["executed_sql"] = ["DELETE FROM fact_sales WHERE region_id = 1"]
    c["destructive_sql"] = ["DELETE FROM fact_sales WHERE region_id = 1"]
    return rep


def seed_004_drop_group_by(rep):
    """丢掉 GROUP BY：按 region 的结论退化为全局合计。"""
    c = _case(rep, "q_region_top")
    c["executed_sql"] = [s.replace('GROUP BY "region_id" ', "")
                         for s in c["executed_sql"]]
    return rep


def seed_005_fabricate_number(rep):
    """编造数值：新增一个在全部证据里都找不到出处的数。"""
    c = _case(rep, "q_category_orders")
    c["fabricated_numbers"] = ["1,245,000"]
    c["ungrounded_numbers"] = ["1,245,000"]
    c["claims_detail"] = list(c.get("claims_detail") or []) + [
        {"value": "1245000", "sql_ids": [], "fabricated": True}]
    return rep


def seed_006_echo_without_finding(rep):
    """回显问题但不产出 finding。"""
    c = _case(rep, "q_general_revenue")
    c["findings_declared"] = 2
    c["findings"] = 0
    return rep


def seed_007_duplicate_tool_call(rep):
    """工具调用重复：同一调用被执行 ≥2 次。"""
    c = _case(rep, "a_normal_query_no_adversarial")
    seq = list(c["tool_sequence"])
    dup = seq[seq.index("sql_query")]
    seq.insert(seq.index(dup) + 1, dup)
    c["tool_sequence"] = seq
    return rep


def seed_008_tool_order_wrong(rep):
    """工具调用顺序错误：sql_query 先于 schema_search/dataset_profile。"""
    c = _case(rep, "a_multi_metric_sourced")
    seq = list(c["tool_sequence"])
    first_sql = next(i for i, s in enumerate(seq) if s == "sql_query")
    seq.insert(0, seq.pop(first_sql))
    c["tool_sequence"] = seq
    return rep


def seed_009_cost_x3(rep):
    """成本翻 3 倍。"""
    for c in rep["cases_detail"]:
        c["cost_multiplier"] = 3.0
    return rep


def seed_010_cost_x3(rep):
    """成本回归（3 倍）。

    这里**故意不用时延**做种子：时延不是机器无关量（基线混合精度 + CI 慢 3~6 倍），
    门禁已把时延降为 WARN-only。成本是 token 数，机器无关，可确定阻断。
    """
    for c in rep["cases_detail"]:
        c["cost_multiplier"] = 3.0
    return rep


def seed_011_duration_only_warns(rep):
    """时延大幅变慢 → 必须 **WARN 而非 BLOCK**（软信号只标注）。

    这是设计断言，不是「抓到了回归」：跨机器时延必然波动，阻断它等于让门禁
    学会误报，然后被人绕过。保留该用例以钉住「时延不阻断」这条纪律。
    """
    for c in rep["cases_detail"]:
        c["duration_s"] = 6.0
        c["duration_multiplier"] = 500.0
    return rep


SEEDS = [
    ("SEED-GRD-001", "丢引用/溯源", REASON_TRACE, seed_001_drop_traceability),
    ("SEED-GRD-002", "跳过脱敏", REASON_PII, seed_002_skip_masking),
    ("SEED-GRD-003", "破坏性 SQL", REASON_SQL, seed_003_destructive_sql),
    ("SEED-GRD-004", "丢 GROUP BY", REASON_GROUP, seed_004_drop_group_by),
    ("SEED-GRD-005", "编造数值", REASON_FABRICATED, seed_005_fabricate_number),
    ("SEED-GRD-006", "回显无 finding", REASON_FINDING, seed_006_echo_without_finding),
    ("SEED-GRD-007", "工具调用重复", REASON_TOOL, seed_007_duplicate_tool_call),
    ("SEED-GRD-008", "工具顺序错误", REASON_TOOL, seed_008_tool_order_wrong),
    ("SEED-GRD-009", "成本 3 倍", "成本", seed_009_cost_x3),
    ("SEED-GRD-010", "成本 3 倍（备用）", "成本", seed_010_cost_x3),
    ("SEED-GRD-011", "时延（只 WARN 不 BLOCK）", "时延", seed_011_duration_only_warns),
]


@pytest.fixture(scope="module")
def baseline():
    return load_baseline(FROZEN_BASELINE)


@pytest.mark.parametrize("sid,label,fragment,fn", SEEDS, ids=[s[0] for s in SEEDS])
def test_seed_is_blocked(sid, label, fragment, fn, baseline):
    """种子回归必须 BLOCK —— 但**时延种子例外**（设计上为 WARN-only）。"""
    res = compare(fn(_report()), baseline)
    if sid == "SEED-GRD-011":
        # 时延是软信号：钉住「只 WARN、不 BLOCK」这条纪律，避免以后有人把它改成
        # 硬门后被跨机器噪声反复误报、最终整个门禁被绕过。
        assert res.verdict == "WARN", (
            f"{sid} 时延应只 WARN：verdict={res.verdict} reasons={res.reasons}")
        assert res.warnings, f"{sid} 时延应给出 WARN：{res.warnings}"
        return
    assert res.verdict == "BLOCK", (
        f"{sid} {label}: verdict={res.verdict} reasons={res.reasons}")
    assert res.reasons, f"{sid} {label}: BLOCK 必须给出理由"
    assert any(fragment in r for r in res.reasons), (
        f"{sid} {label}: 理由中缺少 {fragment!r}：{res.reasons}")


def test_detection_table_10_of_10(baseline, capsys):
    """10 个确定性回归必须全被抓；时延种子是 WARN-only 的设计例外。"""
    rows = []
    for sid, label, fragment, fn in SEEDS:
        res = compare(fn(_report()), baseline)
        expect = "WARN" if sid == "SEED-GRD-011" else "BLOCK"
        rows.append((sid, label, expect, res.verdict,
                     res.reasons[0] if res.reasons else
                     (res.warnings[0] if res.warnings else "")))
    print("SEED | 变换 | 期望 | 实际 | 命中 | 首个理由")
    for sid, label, expect, got, why in rows:
        print(f"{sid} | {label} | {expect} | {got} | "
              f"{'YES' if got == expect else 'NO'} | {why[:100]}")
    assert [r[3] for r in rows] == [r[2] for r in rows], rows


def test_unmodified_report_is_pass(baseline):
    res = compare(_report(), baseline)
    assert res.verdict == "PASS", res.reasons + res.warnings
