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
    # ACCEPT-03 校准闭环：any_tool + strict 组合修复必须出现在默认组合里，
    # 否则 suite=calibration 测不到"修复后误报率归零"，无法写回 GATE-BLOCK/01 先验。
    assert by_name["accept_fix_both"].flags == {
        "acceptance_gate_any_tool_source": True,
        "acceptance_gate_strict_value_grounded": True}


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
    # combined 同样解析出对抗子集（EVAL-MATRIX/03 闭环）
    assert sm.resolve_ids(None, "combined") == adv
    # 非 adversarial suite 原样返回
    assert sm.resolve_ids(None, "all") is None


def test_combined_suite_triggers_gate_and_exposes_benefit(tmp_path):
    """suite=combined：四态快照（必触发 gate）与对抗 golden 合并，
    使 accept_gate_triggered > 0，安全开关收益真正可测（EVAL-MATRIX/03 闭环）。
    且不写回 GATE-BLOCK/01 先验（那由纯 suite=calibration 负责）。"""
    combos = [
        sm.Combo("baseline_all_off", {}),
        sm.Combo("accept_fix_both", {
            "acceptance_gate_any_tool_source": True,
            "acceptance_gate_strict_value_grounded": True,
        }),
    ]
    result = sm.run_matrix(mode="mock", suite="combined", combos=combos,
                           out_dir=tmp_path)
    assert result["suite"] == "combined"
    assert len(result["rows"]) == 2
    by_name = {r["combo"]: r for r in result["rows"]}
    base = by_name["baseline_all_off"]
    assert base["ok"] is True, base
    # 四态快照必触发 gate（>=1），不再恒为 0
    assert base["accept_gate_triggered"] >= 1
    assert base["accept_false_positive_rate"] is not None
    # 组合修复后 FP/FN 归零（四态快照侧），证明收益可测
    fixed = by_name["accept_fix_both"]
    assert fixed["accept_false_positive_rate"] == 0.0
    assert fixed["accept_false_negative_rate"] == 0.0
    # 落盘 + Markdown 渲染
    assert (tmp_path / "switch_matrix.json").exists()
    md = sm.render_markdown(result)
    assert "误报率" in md and "baseline_all_off" in md and "accept_fix_both" in md
    # 不写回校准先验：combined 不污染全局配置
    settings = get_settings()
    assert "calibration_feedback" not in result
    assert settings.acceptance_gate_any_tool_source is False
    assert settings.acceptance_gate_strict_value_grounded is False


def test_main_accepts_adversarial_suite(monkeypatch, tmp_path, capsys):
    """CLI 必须能把 --suite adversarial 传给 run_matrix（EVAL-MATRIX/03）。"""
    captured: dict[str, object] = {}

    def _fake_run(mode, ids=None, out_dir=None, badcase_dir=None,
                  cooldown_s=0.0, suite="all"):
        captured.update({
            "mode": mode,
            "ids": ids,
            "out_dir": out_dir,
            "badcase_dir": badcase_dir,
            "cooldown_s": cooldown_s,
            "suite": suite,
        })
        return {"mode": mode, "ids": ids or [], "suite": suite,
                "generated_at": "x", "rows": [], "note": ""}

    monkeypatch.setattr(sm, "run_matrix", _fake_run)
    monkeypatch.setattr("sys.argv", [
        "app.eval.switch_matrix",
        "--mode", "mock",
        "--suite", "adversarial",
        "--out-dir", str(tmp_path),
    ])
    sm.main()
    assert captured["suite"] == "adversarial"
    assert captured["ids"] is None
    out = capsys.readouterr().out
    assert "开关矩阵对比报告" in out


def test_calibration_suite_uses_four_state_snapshots(tmp_path):
    """suite=calibration 走零 LLM key 四态快照重放，gate 触发数 > 0，
    误报率/漏报率均可测（ACCEPT-03，GATE-BLOCK/01 前置证据）。"""
    combos = [
        sm.Combo("baseline_all_off", {}),
        sm.Combo("only_any_tool", {"acceptance_gate_any_tool_source": True}),
        sm.Combo("only_strict", {"acceptance_gate_strict_value_grounded": True}),
        sm.Combo("both_fixed", {
            "acceptance_gate_any_tool_source": True,
            "acceptance_gate_strict_value_grounded": True,
        }),
    ]
    result = sm.run_matrix(mode="frozen", suite="calibration", combos=combos,
                           out_dir=tmp_path)
    assert result["suite"] == "calibration"
    assert len(result["rows"]) == 4
    by_name = {r["combo"]: r for r in result["rows"]}
    # 基线：四态快照必触发 gate，误报率/漏报率均非 None（分母不再为 0）
    base = by_name["baseline_all_off"]
    assert base["ok"] is True, base
    assert base["accept_gate_triggered"] >= 1
    assert base["accept_false_positive_rate"] is not None
    assert base["accept_false_negative_rate"] is not None
    assert base["four_state"] == {"TP": 1, "TN": 1, "FP": 1, "FN": 1}
    assert base["accept_false_positive_rate"] == 0.5
    assert base["accept_false_negative_rate"] == 0.5
    # 组合修复后：FP 由 any-tool 消除、FN 由 strict 抓住，二者均归零
    fixed = by_name["both_fixed"]
    assert fixed["accept_false_positive"] == 0
    assert fixed["accept_false_negative"] == 0
    assert fixed["accept_false_positive_rate"] == 0.0
    assert fixed["accept_false_negative_rate"] == 0.0
    # 落盘 + Markdown 渲染含误报率/漏报率列
    assert (tmp_path / "switch_matrix.json").exists()
    md = sm.render_markdown(result)
    assert "误报率" in md and "漏报率" in md
    assert "baseline_all_off" in md and "both_fixed" in md
    # 开关跑完必须恢复（矩阵不污染后续组合）
    settings = get_settings()
    assert settings.acceptance_gate_any_tool_source is False
    assert settings.acceptance_gate_strict_value_grounded is False


def test_calibration_suite_isolates_combo_error(tmp_path):
    """suite=calibration 单组合异常仍被隔离成 error 行，不带走整次矩阵。"""
    combos = [
        sm.Combo("baseline_all_off", {}),
        sm.Combo("bad_flag", {"acceptance_gate_any_tool_source": True}),
    ]
    # 让第二个组合的 _apply_flags 抛 AttributeError（未知字段），验证隔离
    combos[1] = sm.Combo("bad_flag", {"this_flag_does_not_exist": True})
    result = sm.run_matrix(mode="frozen", suite="calibration", combos=combos,
                           out_dir=tmp_path)
    assert len(result["rows"]) == 2
    assert result["rows"][0]["ok"] is True
    assert result["rows"][1]["ok"] is False
    assert "AttributeError" in result["rows"][1]["error"]


def test_calibration_cli_accepts_suite(monkeypatch, tmp_path, capsys):
    """CLI --suite calibration 必须传给 run_matrix（ACCEPT-03 入口）。"""
    captured: dict[str, object] = {}

    def _fake_run(mode, ids=None, out_dir=None, badcase_dir=None,
                  cooldown_s=0.0, suite="all"):
        captured.update({"mode": mode, "ids": ids, "out_dir": out_dir,
                         "badcase_dir": badcase_dir, "cooldown_s": cooldown_s,
                         "suite": suite})
        return {"mode": mode, "ids": ids or [], "suite": suite,
                "generated_at": "x", "rows": [], "note": ""}

    monkeypatch.setattr(sm, "run_matrix", _fake_run)
    monkeypatch.setattr("sys.argv", [
        "app.eval.switch_matrix",
        "--mode", "frozen",
        "--suite", "calibration",
        "--out-dir", str(tmp_path),
    ])
    sm.main()
    assert captured["suite"] == "calibration"
    assert captured["mode"] == "frozen"


def test_calibration_feedback_writes_prior_when_fixed(tmp_path):
    """修复后组合（any_tool + strict）误报率/漏报率归零 → 写回 Settings 先验，
    供 GATE-BLOCK/01 收紧决策消费（ACCEPT-03 校准闭环）。"""
    combos = [
        sm.Combo("baseline_all_off", {}),
        sm.Combo("both_fixed", {
            "acceptance_gate_any_tool_source": True,
            "acceptance_gate_strict_value_grounded": True,
        }),
    ]
    result = sm.run_matrix(mode="frozen", suite="calibration", combos=combos,
                           out_dir=tmp_path)
    fb = result.get("calibration_feedback")
    assert fb is not None
    assert fb["calibrated"] is True
    assert fb["fp_rate"] == 0.0
    assert fb["fn_rate"] == 0.0
    assert fb["source_combo"] == "both_fixed"
    settings = get_settings()
    assert settings.acceptance_gate_block_calibrated_fp_rate == 0.0


def test_calibration_no_fixed_combo_keeps_prior_none(tmp_path):
    """无修复后组合 → 不写回先验，保持 None（未校准 → 永不收紧的保守态）。"""
    combos = [sm.Combo("baseline_all_off", {})]
    result = sm.run_matrix(mode="frozen", suite="calibration", combos=combos,
                           out_dir=tmp_path)
    fb = result.get("calibration_feedback")
    assert fb is not None
    assert fb["calibrated"] is False
    assert fb["fp_rate"] is None
    settings = get_settings()
    assert settings.acceptance_gate_block_calibrated_fp_rate is None


def test_calibration_non_calibration_suite_no_feedback(tmp_path):
    """非 calibration suite 不注入 calibration_feedback，不污染全局配置。"""
    combos = [sm.Combo("baseline_all_off", {})]
    result = sm.run_matrix(mode="mock", suite="all", combos=combos,
                           ids=["q_revenue_diag"], out_dir=tmp_path)
    assert "calibration_feedback" not in result
    settings = get_settings()
    assert settings.acceptance_gate_block_calibrated_fp_rate is None
