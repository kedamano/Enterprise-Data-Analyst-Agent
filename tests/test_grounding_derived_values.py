"""grounding 派生值识别 —— 修 gate 对合法派生结论的误报。

真实基线（real_eval_1796712712.json, q_revenue_diag）实测：Analyst 输出的
``2116``（= 35078-32962）、``1,154.8 万``（= 11548000/10000）都是合法派生，
但 strict 逐字口径判 value_absent_from_step → 误报。

修法：``value_in_step`` 加两层有界放宽——单位换算 + 同步骤减法。本测试
钉住三类合法派生判**有出处**、真编造判**无出处**，防将来又退化回逐字口径。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.core.agents.data_analyst.acceptance_gate import audit_findings
from app.core.grounding import step_value_index, value_in_step, value_match_kind


def _results(*values: float, step_id: str = "step_5") -> list:
    """一个 SUCCESS SQL 步骤，输出里带这些数值。"""
    return [SimpleNamespace(
        step_id=step_id, tool="sql_query", status="SUCCESS",
        output={"rows": [{"v": v} for v in values]})]


def test_direct_match_unchanged():
    """逐字匹配仍然工作——不因加派生层而退化。"""
    idx = step_value_index(_results(35078.0))
    assert value_in_step(35078, "step_5", idx)
    assert value_match_kind(35078, "step_5", idx) == "direct"


def test_unit_conversion_detected():
    """11548000 / 10000 = 1154.8 万 —— 报告值 × 10000 命中步骤值。"""
    idx = step_value_index(_results(11548000.0))
    assert value_in_step(1154.8, "step_5", idx)
    assert value_match_kind(1154.8, "step_5", idx) == "unit_conversion"


def test_same_step_diff_detected():
    """35078 - 32962 = 2116 —— 同一步骤两个值的减法派生。"""
    idx = step_value_index(_results(35078.0, 32962.0))
    assert value_in_step(2116, "step_5", idx)
    assert value_match_kind(2116, "step_5", idx) == "same_step_diff"


def test_fabricated_value_still_ungrounded():
    """真编造值（随机数）必须仍然判无出处——放宽不变成无边界。"""
    idx = step_value_index(_results(35078.0, 32962.0, 11548000.0))
    assert not value_in_step(99999.7, "step_5", idx)
    assert value_match_kind(99999.7, "step_5", idx) is None


def test_cross_step_diff_not_detected():
    """跨步骤算术拼凑必须判无出处——否则任意两数相减都能算"有出处"。"""
    results = [
        SimpleNamespace(step_id="step_1", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 100.0}]}),
        SimpleNamespace(step_id="step_2", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 37.0}]}),
    ]
    idx = step_value_index(results)
    # 63 = 100 - 37，但它们不在同一步骤 → 不算
    assert not value_in_step(63, "step_1", idx)
    assert value_match_kind(63, "step_1", idx) is None


def test_acceptance_gate_uses_derived_matching():
    """端到端：gate audit 对派生值 finding 不再误报 failed。"""
    results = _results(35078.0, 32962.0)
    findings = [SimpleNamespace(
        finding="环比增长", evidence=[SimpleNamespace(
            value=2116, sql_id="step_5")])]
    audit = audit_findings(findings, results, strict=True, any_tool=True)
    assert audit["failed"] == []
    assert audit["coverage"] == 1.0


def test_large_table_fabricated_still_red():
    """大表（值数 > 50）下编造值仍无出处——O(n log n) 不跳过但也不放大。"""
    idx = step_value_index(_results(*(i * 0.5 for i in range(100))))
    # 9999.7 远大于集合最大两值之和（49.5+49.5=99），且差/和均不可达
    assert value_match_kind(9999.7, "step_5", idx) is None


def test_medium_table_diff_still_detected():
    """真实基线 q_region_top：loop_s8 有 75 个数值 token，
    16171021.74 - 10828418.42 = 5342603.32 仍是**同一步骤**合法派生，
    不能因为值数超过 50 就整段跳过 pairwise。"""
    filler = [float(i) for i in range(70)]  # 凑够 75 个 token
    idx = step_value_index(_results(*filler, 16171021.74, 10828418.42,
                                    16171021.74 - 10828418.42 + 1e6,
                                    16171021.74 - 10828418.42 - 1e6,
                                    7.5))
    assert value_match_kind(5342603.32, "step_5", idx) == "same_step_diff"


def test_huge_table_diff_detected_not_skipped():
    """步骤值很多（> 200）时同步骤派生仍要识别，不能整步跳过（q_region_top 回归）。

    真实基线：loop_s8 有 10 行 × 7 列 ≈ 113 个数值 token，
    16171021.74 - 10828418.42 = 5342603.32 是同一行（华北 H1 − H2）的合法派生。
    原实现以值数上限为由整段跳过减法判定，导致合法派生被判"无出处"。
    """
    filler = [float(i) * 7.13 for i in range(398)]
    vals = filler + [16171021.74, 10828418.42]
    idx = step_value_index(_results(*vals))
    assert len(idx["step_5"]) > 200
    assert value_match_kind(5342603.32, "step_5", idx) == "same_step_diff"


def test_huge_table_fabricated_and_cross_step_still_red():
    """大步骤值多不影响判定强度：编造值 / 跨步骤拼凑仍然判无出处。"""
    vals = [float(i) * 7.13 for i in range(400)]
    idx = step_value_index(_results(*vals))
    # 编造：既不在 1% 容差的步骤值网格上，也不是任意两值之差
    assert value_match_kind(1.2345, "step_5", idx) is None
    # 跨步骤：a 在 step_5，b 在 step_6，a - b 不得借两步骤拼凑
    idx2 = step_value_index(
        _results(*[float(i) * 7.13 for i in range(300)], step_id="step_5")
        + _results(*[float(i) * 3.7 for i in range(300)], step_id="step_6")
    )
    assert "step_5" in idx2 and "step_6" in idx2
    a = idx2["step_5"][10]
    b = idx2["step_6"][10]
    assert value_match_kind(a - b, "step_5", idx2) is None


def test_percent_direction_detected():
    """报告写 23.97，步骤存 0.2397（= 23.97 / 100）——百分比反方向也要判有出处。

    q_category_orders 真实基线：F4 的 ``23.97%`` 引用 loop_s10，但 loop_s10 里
    存的是 ``0.2397``（比率），不是 ``23.97``。``_unit_scaled_in_values`` 只做
    ``v × 100``（报告 0.2397 对应步骤 23.97），漏了 ``v ÷ 100`` 方向。
    """
    idx = step_value_index(_results(0.2397))
    assert value_in_step(23.97, "step_5", idx)
    assert value_match_kind(23.97, "step_5", idx) == "unit_conversion"


def test_same_step_sum_detected():
    """同一步骤后缀和：172350 = 88266 + 84084——加法派生也判有出处。

    q_category_orders F4：``88,266 + 84,084 = 172,350`` 是同一行/同一步骤的
    合法合计，原实现只认减法，漏了加法。
    """
    idx = step_value_index(_results(88266.0, 84084.0))
    assert value_in_step(172350.0, "step_5", idx)
    # _results 产生结构化 rows，step_value_index 会把同列后缀和 172350
    # 直接放进 by_step，所以直接匹配（direct）是正确的标签。
    assert value_match_kind(172350.0, "step_5", idx) == "direct"


def test_any_successful_step_reference_fix():
    """sql_id 引用错步骤，但值在**其它成功步骤**真实存在——合法引用错误。

    q_category_orders：``691.33`` 挂 loop_s5，实际在 loop_s8/loop_s12 里。这是
    模型引用错了步骤，不是编造。兜底层只放行"任一成功步骤直接存在/单位换算"，
    不放行任意加减——否则任意成功步骤有任意两数就能拼出编造值。
    """
    results = [
        SimpleNamespace(step_id="loop_s5", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 1.0}]}),
        SimpleNamespace(step_id="loop_s8", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 691.33}]}),
    ]
    idx = step_value_index(results)
    assert value_match_kind(691.33, "loop_s5", idx) == "any_successful_step"


def test_cross_step_sum_still_red():
    """跨步骤加法不判有出处——避免任意成功步骤两数拼凑。"""
    results = [
        SimpleNamespace(step_id="step_1", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 100.0}]}),
        SimpleNamespace(step_id="step_2", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 37.0}]}),
    ]
    idx = step_value_index(results)
    # 137 = 100 + 37 跨步骤，但兜底层不认跨步骤加法 → 无出处
    assert value_match_kind(137.0, "step_1", idx) is None


def test_same_step_ratio_detected():
    """同一步骤比例：187 / 780 × 100 = 23.97 判有出处。"""
    idx = step_value_index(_results(187.0, 780.0))
    assert value_in_step(23.97, "step_5", idx)
    assert value_match_kind(23.97, "step_5", idx) == "same_step_ratio"


def test_same_column_total_ratio_detected():
    """同列跨行后缀和作为分母：36127986.66 / 144857578.40 × 100 = 24.94。

    q_category_orders 真实基线：三产品营收 72518295.15 + 36127986.66 +
    36211296.59 = 144857578.40（同列跨行合计），分子在单行、分母是合计，
    只有占比 24.94 是 Analyst 的除法结论。后缀和补充后应判有出处。
    """
    results = [
        SimpleNamespace(
            step_id="loop_s5", tool="sql_query", status="SUCCESS",
            output={"rows": [
                {"product": "Service", "revenue_sum": 72518295.15},
                {"product": "Software", "revenue_sum": 36127986.66},
                {"product": "Hardware", "revenue_sum": 36211296.59},
            ]}),
    ]
    idx = step_value_index(results)
    assert value_in_step(24.94, "loop_s5", idx)
    assert value_match_kind(24.94, "loop_s5", idx) == "same_step_ratio"


def test_same_column_total_detected_as_sum():
    """同列跨行合计也直接判有出处（后缀和补充）。"""
    results = [
        SimpleNamespace(
            step_id="loop_s5", tool="sql_query", status="SUCCESS",
            output={"rows": [
                {"product": "Service", "revenue_sum": 72518295.15},
                {"product": "Software", "revenue_sum": 36127986.66},
                {"product": "Hardware", "revenue_sum": 36211296.59},
            ]}),
    ]
    idx = step_value_index(results)
    assert value_in_step(144857578.40, "loop_s5", idx)
    # 这里结构化 rows 会触发后缀和，把 144857578.40 直接放进 by_step，
    # 所以直接匹配（direct）是正确标签——它已经作为后缀和出现在索引里。
    assert value_match_kind(144857578.40, "loop_s5", idx) == "direct"


def test_ratio_does_not_allow_arbitrary():
    """编造百分比仍判无出处：77.77 不在合法比例网格上。"""
    idx = step_value_index(_results(187.0, 780.0))
    assert value_match_kind(77.77, "step_5", idx) is None


def test_cross_step_ratio_still_red():
    """跨步骤比例不判有出处：a 在 step_1、b 在 step_2，无法验证。"""
    results = [
        SimpleNamespace(step_id="step_1", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 187.0}]}),
        SimpleNamespace(step_id="step_2", tool="sql_query", status="SUCCESS",
                        output={"rows": [{"v": 780.0}]}),
    ]
    idx = step_value_index(results)
    assert value_match_kind(23.97, "step_1", idx) is None
