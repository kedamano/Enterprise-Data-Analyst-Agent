"""报告正文 grounding 派生值识别 —— 修 real eval 假红。

真实基线（real_eval_1796712712.json, q_revenue_diag）实测：gates.grounded_numbers
passed=false，violations=3 —— ``1,154.8``（=11547661.58/10000）、
``1,545.2``、``2,116``（=35078-32962）都是合法派生，但 ``ungrounded_numbers``
原来只把 ground 集合（原始 SQL 值）与报告 token 直接 1% 比对，派生值永远判不到。

修法：``ungrounded_numbers`` 把 ground 集合**局部**扩一层单位换算（万/亿/百分比）
和同步骤 pairwise 差值。本测试钉住三类派生判 grounded、真编造判红。
"""
from __future__ import annotations

from types import SimpleNamespace as NS

from app.eval.runner import ungrounded_numbers


def _step2_tools() -> list:
    """复现 q_revenue_diag 的 step_2：营收(元) + 订单数。"""
    return [NS(step_id="step_2", tool="sql_query", status="SUCCESS", output={
        "rows": [{"q": "2024Q2", "revenue": 11547661.58, "orders": 35078},
                 {"q": "2024Q3", "revenue": 15451778.58, "orders": 32962}]})]


def test_unit_conversion_wan_grounded():
    """1,154.8 万 = 11547661.58/10000 → 报告写换算值应有出处。"""
    report = "上季营收 1,545.2万，本季营收 1,154.8万"
    bad = ungrounded_numbers(report, _step2_tools(), [], min_abs=1000.0)
    assert "1,154.8" not in bad
    assert "1,545.2" not in bad


def test_same_step_diff_grounded():
    """2,116 = 35,078-32,962 → 同步骤减法派生应有出处。"""
    report = "订单数环比 +2,116"
    bad = ungrounded_numbers(report, _step2_tools(), [], min_abs=1000.0)
    assert "2,116" not in bad


def test_fabricated_still_flagged():
    """真编造值（不在输出、非减法、非换算）必须判红。"""
    report = "营收 9,876,543 元，预计 88,888,888 元"
    bad = ungrounded_numbers(report, _step2_tools(), [], min_abs=1000.0)
    assert "9,876,543" in bad
    assert "88,888,888" in bad


def test_cross_step_diff_still_flagged():
    """跨步骤算术拼凑仍判红——防"任意两数相减都有出处"。"""
    tools = [
        NS(step_id="s1", tool="sql_query", status="SUCCESS",
           output={"rows": [{"v": 5000000.0}]}),
        NS(step_id="s2", tool="sql_query", status="SUCCESS",
           output={"rows": [{"v": 3100000.0}]}),
    ]
    # 1,900,000 = 5,000,000-3,100,000，但两数分属 s1/s2 不同步骤 → 不算出处
    bad = ungrounded_numbers("营收 1,900,000 元", tools, [], min_abs=1000.0)
    assert "1,900,000" in bad
