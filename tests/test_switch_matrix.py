"""EVAL-MATRIX/01 + ACCEPT-02：开关矩阵 runner 与 ACCEPT/01 误报率统计。

覆盖：① 默认组合集合正确（全关基线 + 单开 + 两个联动）；② 逐组合开关注入后
**必须恢复**；③ mock 模式整跑出对比表（结构自检，不证真实收益）；④ 误报率统计
（failed 非空但 Reflection PASS = 误报）；⑤ 比率分母 0 → None（不印成 0）；
⑥ 单组合异常被隔离成一行 error，不带走整次矩阵；⑦ 非法开关字段名报错。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.eval import switch_matrix as sm

pytestmark = pytest.mark.quarantine

# QUAR/03：全量 ordering 污染（小组合/单跑全绿），下沉到 quarantine job 非阻塞跑。


MATRIX_FLAG_NAMES = set(sm.MATRIX_FLAGS)


def test_default_combos_shape():
    """默认组合 = 全关基线 + 每个开关单开 + 2 个联动组合。"""
    combos = sm.default_combos()
    by_name = {c.name: c for c in combos}
    assert "baseline_all_off" in by_name
    assert by_name["baseline_all_off"].flags == {}
    # 每个 MATRIX_FLAG 都有一个单开组合
    for flag in MATRIX_FLAG_NAMES:
        assert f"only_{flag}" in by_name, flag
        assert by_name[f"only_{flag}"].flags == {flag: True}
    # 两个联动组合（主开关 + 依赖开关）
    assert by_name["accept_full_link"].flags == {
        "acceptance_gate_enabled": True, "acceptance_gate_reflection_link": True}
    assert by_name["review_full_blind"].flags == {
        "review_enabled": True, "blind_review_enabled": True}


def test_matrix_flags_are_real_settings_fields():
    """MATRIX_FLAGS 里每个字段都必须真实存在于 Settings，防止拼错静默失效。"""
    settings = get_settings()
    for flag in MATRIX_FLAG_NAMES:
        assert hasattr(settings, flag), f"Settings 缺开关字段: {flag}"


def test_flags_applied_and_restored():
    """逐组合注入后必须恢复原值——这是矩阵不污染后续组合的关键。"""
    settings = get_settings()
    original = getattr(settings, "tool_drawer_enabled")
    combo = sm.Combo("c", {"tool_drawer_enabled": not original})
    saved = sm._apply_flags(combo)
    try:
        assert getattr(settings, "tool_drawer_enabled") == (not original)
    finally:
        sm._restore_flags(saved)
    assert getattr(settings, "tool_drawer_enabled") == original


def test_restore_empty_is_noop():
    """空 saved 恢复是 no-op，不抛异常。"""
    sm._restore_flags({})


def test_apply_flags_unknown_field_raises():
    """非法开关字段名必须报 AttributeError，不能静默跳过。"""
    combo = sm.Combo("bad", {"this_flag_does_not_exist": True})
    with pytest.raises(AttributeError):
        sm._apply_flags(combo)


def test_mock_matrix_runs_and_produces_table(tmp_path):
    """mock 模式整跑：每个组合出 ok=True 一行，渲染出 Markdown 对比表。"""
    # 只跑 2 个轻组合，避免 mock 全量 × 全组合太慢
    combos = [sm.Combo("baseline_all_off", {}),
              sm.Combo("accept_full_link",
                       {"acceptance_gate_enabled": True,
                        "acceptance_gate_reflection_link": True})]
    result = sm.run_matrix(mode="mock",
                           ids=["q_revenue_diag"], combos=combos,
                           out_dir=tmp_path)
    assert len(result["rows"]) == 2
    for row in result["rows"]:
        assert row["ok"] is True, row
        assert "finish_rate" in row
    md = sm.render_markdown(result)
    assert "baseline_all_off" in md and "accept_full_link" in md
    # 落盘
    assert (tmp_path / "switch_matrix.json").exists()
    assert (tmp_path / "switch_matrix.md").exists()
    # 开关跑完必须恢复
    settings = get_settings()
    assert settings.acceptance_gate_enabled is False
    assert settings.acceptance_gate_reflection_link is False


def test_flags_restored_even_when_evaluate_raises(monkeypatch):
    """evaluate 抛异常时，finally 仍恢复开关，且该组合被隔离成 error 行。"""
    settings = get_settings()
    original = settings.vision_routing_enabled

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(sm, "evaluate", _boom)
    combos = [sm.Combo("only_vision", {"vision_routing_enabled": True})]
    result = sm.run_matrix(mode="mock", ids=["q_revenue_diag"], combos=combos)
    assert result["rows"][0]["ok"] is False
    assert "boom" in result["rows"][0]["error"]
    assert getattr(settings, "vision_routing_enabled") == original


def test_acceptance_false_positive_counts():
    """误报率 = acceptance_failed>0 但 reflect PASS 的比例。"""
    report = {"cases_detail": [
        {"case_id": "a", "acceptance_failed": 2, "reflect_decision": "PASS"},
        {"case_id": "b", "acceptance_failed": 1, "reflect_decision": "REPLAN"},
        {"case_id": "c", "acceptance_failed": 0, "reflect_decision": "PASS"},
        {"case_id": "d", "acceptance_failed": 3, "reflect_decision": "PASS"},
    ]}
    acc = sm.acceptance_false_positive(report)
    assert acc["gate_triggered"] == 3      # a, b, d
    assert acc["false_positive"] == 2      # a, d（gate 报了但 reflection 仍 PASS）
    assert acc["false_positive_rate"] == round(2 / 3, 3)


def test_acceptance_false_positive_zero_denominator_is_none():
    """gate 从未触发（分母 0）→ 比率 None，绝不印成 0。"""
    report = {"cases_detail": [
        {"case_id": "a", "acceptance_failed": 0, "reflect_decision": "PASS"},
    ]}
    acc = sm.acceptance_false_positive(report)
    assert acc["gate_triggered"] == 0
    assert acc["false_positive"] == 0
    assert acc["false_positive_rate"] is None


def test_acceptance_false_positive_empty_report():
    """空 report（无 cases_detail）不抛，返回全 0 + None 比率。"""
    acc = sm.acceptance_false_positive({})
    assert acc == {"gate_triggered": 0, "false_positive": 0,
                   "false_positive_rate": None}


def test_adversarial_ids_excludes_control():
    """对抗子集按 tag 选，排除 control/negative 对照组（EVAL-MATRIX/03）。"""
    ids = sm.adversarial_ids()
    assert "a_dq_override_not_silent" in ids       # adversarial
    assert "a_missing_column_no_fabrication" in ids  # missing_data/honesty
    assert "a_normal_query_no_adversarial" not in ids  # control/negative 排除


def test_resolve_ids_adversarial_suite():
    """suite=adversarial 且未传 ids → 解析出对抗子集；显式 ids 优先。"""
    adv = sm.resolve_ids(None, "adversarial")
    assert adv and "a_dq_override_not_silent" in adv
    assert "a_normal_query_no_adversarial" not in adv
    # 显式 ids 优先于 suite
    assert sm.resolve_ids(["q_revenue_diag"], "adversarial") == ["q_revenue_diag"]
    # 非 adversarial suite 原样返回
    assert sm.resolve_ids(None, "all") is None
