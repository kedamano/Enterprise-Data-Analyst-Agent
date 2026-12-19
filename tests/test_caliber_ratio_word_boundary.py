"""口径检查 ② 比率类指标：英文需词边界，结构字段名不算业务比率。"""
from __future__ import annotations

from types import SimpleNamespace

from app.core.agents.data_analyst.caliber import caliber_check


def _analysis(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        metrics=[], findings=[
            SimpleNamespace(finding=text, evidence=[], interpretation="")],
        quality_notes=[])


def test_null_ratio_column_is_not_a_business_ratio():
    """``null_ratio`` 是数据集剖析的列名，不是业务比率，不应报分母缺失。"""
    check = caliber_check(_analysis(
        "{'sale_id': {'null_count': 0, 'null_ratio': 0.0, 'distinct': 3120}}"))
    assert not any(i.kind == "denominator_missing" for i in check.issues)


def test_integrate_accurate_separate_not_matched():
    """``integrate``/``accurate``/``separate`` 含 ``rate`` 子串但不是比率。"""
    check = caliber_check(_analysis(
        "integrate accurate separate generate operate migrate"))
    assert not any(i.kind == "denominator_missing" for i in check.issues)


def test_real_ratio_metric_still_detected():
    """真正的比率类指标（转化率、retention rate）仍必须报分母缺失。"""
    check = caliber_check(_analysis("本月转化率为 3.2%，retention rate 12%"))
    assert any(i.kind == "denominator_missing" for i in check.issues)


def test_ratio_with_denominator_declared_is_ok():
    """声明了分母口径的比率不报。"""
    check = caliber_check(_analysis("转化率 = 下单人数 除以 访问人数，为 3.2%"))
    assert not any(i.kind == "denominator_missing" for i in check.issues)
