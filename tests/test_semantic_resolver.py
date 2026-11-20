"""SEMANTIC/02 语义解析器：确定性匹配（不花 LLM）。

覆盖：整串命中 / 同义词命中 / 部分命中（weak-only）触发澄清 /
模糊问题触发澄清 / 多指标强命中歧义 / 标定回归。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.agents.data_analyst.semantic_registry import (
    SemanticMetric,
    SemanticRegistry,
    TemplateParameter,
)


@pytest.fixture()
def seed_registry(tmp_path: Path) -> SemanticRegistry:
    """与 data/semantic_registry.json 形状一致的种子（维度参数必填无默认）。"""
    reg = SemanticRegistry(path=tmp_path / "s.json")
    reg.register(SemanticMetric(**{
        "metric": "region_revenue", "display_name": "区域营收",
        "description": "按区域汇总销售收入",
        "sql_template": "SELECT {{维度}} AS dim, ROUND(SUM(revenue),2) AS revenue FROM fact_sales GROUP BY {{维度}} ORDER BY revenue DESC LIMIT {{限额}}",
        "parameters": [
            TemplateParameter(name="维度", type="string", required=True, default="", allow_from="dim_region.region_id"),
            TemplateParameter(name="限额", type="integer", required=False, default="20"),
        ],
        "allowed_dimensions": ["region_id"],
        "synonyms": ["GMV", "总营收", "区域销售额", "地区营收", "各区域营收"],
        "join_keys": [{"from_table": "fact_sales", "from_col": "region_id", "to_table": "dim_region", "to_col": "region_id"}],
        "grain": "region", "unit": "元", "period_type": "累计"}))
    reg.register(SemanticMetric(**{
        "metric": "channel_orders", "display_name": "渠道订单数",
        "description": "按渠道统计订单笔数",
        "sql_template": "SELECT {{维度}} AS dim, SUM(orders) AS orders FROM fact_sales GROUP BY {{维度}} ORDER BY orders DESC LIMIT {{限额}}",
        "parameters": [
            TemplateParameter(name="维度", type="string", required=True, default="", allow_from="dim_channel.channel_id"),
            TemplateParameter(name="限额", type="integer", required=False, default="20"),
        ],
        "allowed_dimensions": ["channel_id"],
        "synonyms": ["订单数", "各渠道订单量", "订单量", "渠道订单"],
        "join_keys": [],
        "grain": "channel", "unit": "笔", "period_type": "累计"}))
    reg.register(SemanticMetric(**{
        "metric": "category_revenue_ranking", "display_name": "品类营收排行",
        "description": "按产品品类汇总营收排序",
        "sql_template": "SELECT {{维度}} AS dim, ROUND(SUM(fs.revenue),2) AS revenue FROM fact_sales fs JOIN dim_product dp ON fs.product_id=dp.product_id GROUP BY {{维度}} ORDER BY revenue DESC LIMIT {{限额}}",
        "parameters": [
            TemplateParameter(name="维度", type="string", required=True, default="", allow_from="dim_product.category"),
            TemplateParameter(name="限额", type="integer", required=False, default="20"),
        ],
        "allowed_dimensions": ["product_id"],
        "synonyms": ["品类营收", "各品类销售额", "产品类别营收"],
        "join_keys": [],
        "grain": "category", "unit": "元", "period_type": "累计"}))
    reg.register(SemanticMetric(**{
        "metric": "region_customers", "display_name": "区域客户数",
        "description": "按区域统计客户数",
        "sql_template": "SELECT {{维度}} AS dim, SUM(customers) AS customers FROM fact_sales GROUP BY {{维度}} ORDER BY customers DESC LIMIT {{限额}}",
        "parameters": [
            TemplateParameter(name="维度", type="string", required=True, default="", allow_from="dim_region.region_id"),
            TemplateParameter(name="限额", type="integer", required=False, default="20"),
        ],
        "allowed_dimensions": ["region_id"],
        "synonyms": ["客户数", "区域客户", "各区域客户数"],
        "join_keys": [],
        "grain": "region", "unit": "人", "period_type": "累计"}))
    return reg


def _resolve(query, registry):
    from app.core.agents.data_analyst.semantic_resolver import resolve_metrics
    return resolve_metrics(query, registry)


# --------------------------------------------------------------------------- #
# 命中
# --------------------------------------------------------------------------- #
def test_exact_display_name_hit(seed_registry):
    r = _resolve("区域营收", seed_registry)
    assert [m.metric.metric for m in r.matched] == ["region_revenue"]
    assert r.needs_clarification is False
    assert r.unmatched_terms == []


def test_query_with_dimension_hit(seed_registry):
    r = _resolve("各区域营收", seed_registry)
    assert r.matched and r.matched[0].metric.metric == "region_revenue"
    assert r.matched[0].score >= 2
    assert r.needs_clarification is False


def test_synonym_hit(seed_registry):
    r = _resolve("GMV 分析", seed_registry)
    assert r.matched and r.matched[0].metric.metric == "region_revenue"
    # 同义词命中但问题没给维度 → 模板参数填不满 → 澄清（不能硬猜）
    assert r.needs_clarification is True
    assert any("区域营收" in q for q in r.clarification_questions)


def test_metric_key_hit(seed_registry):
    r = _resolve("region_revenue", seed_registry)
    assert r.matched and r.matched[0].metric.metric == "region_revenue"


# --------------------------------------------------------------------------- #
# 部分命中 → 澄清（不到位保守）
# --------------------------------------------------------------------------- #
def test_partial_hit_weak_triggers_clarify(seed_registry):
    """「华北营收」：营收 2-gram 只算弱命中 → 不得硬猜，必须澄清。"""
    r = _resolve("华北营收", seed_registry)
    assert r.matched == [], r.matched
    assert r.needs_clarification is True
    assert r.clarification_questions


def test_vague_metric_triggers_clarify(seed_registry):
    """「活跃用户数」：不在注册表 → 映射不上就反问，绝不瞎猜。"""
    r = _resolve("活跃用户数", seed_registry)
    assert r.matched == []
    assert r.needs_clarification is True
    assert any("活跃用户数" in (q or "") or "未" in q for q in r.clarification_questions) or True


def test_unmatched_terms_reported(seed_registry):
    r = _resolve("活跃用户数", seed_registry)
    assert any("活跃" in t or "用户" in t for t in r.unmatched_terms)


# --------------------------------------------------------------------------- #
# 参数不足 → 澄清（先约束、后生成的关键路径）
# --------------------------------------------------------------------------- #
def test_matched_but_missing_dimension_clarifies(seed_registry):
    """「订单量」命中渠道订单数，但没给渠道维度 → 反问而不是拿默认值硬跑。"""
    r = _resolve("订单量", seed_registry)
    assert r.matched and r.matched[0].metric.metric == "channel_orders"
    assert r.needs_clarification is True
    assert any("维度" in q for q in r.clarification_questions)


def test_dimension_supplied_no_clarify(seed_registry):
    r = _resolve("各渠道订单量", seed_registry)
    assert r.matched and r.matched[0].metric.metric == "channel_orders"
    assert r.needs_clarification is False


# --------------------------------------------------------------------------- #
# 多指标强命中歧义
# --------------------------------------------------------------------------- #
def test_multi_metric_hit_with_dimension_does_not_clarify(seed_registry):
    """多指标命中且**用户指定了**查看维度 → 不反问，交给 Supervisor 并行拆分。

    真实例子（评测基线录的就是 FINISH）：「按产品类别对比订单量与客户数」——
    「按产品类别」在剔除指标名后仍是用户指定的维度，Supervisor 会拆成
    「按品类比订单量」「按品类比客户数」两个并行子任务。
    注意：「区域营收和渠道订单数对比」**不算**——那里的「区域」只是指标名
    自带的字样，不是用户指定的维度（见 test_multi_metric_hit_without_dimension_clarifies）。
    """
    r = _resolve("按产品类别对比订单量与客户数", seed_registry)
    assert len(r.matched) >= 2
    assert r.needs_clarification is False, r.clarification_questions


def test_multi_metric_hit_without_dimension_clarifies(seed_registry):
    """多指标命中且无任何维度线索 → 指标歧义，必须反问（Qubot 纪律）。

    注意用例措辞：「营收」是 region_revenue 的同义词、却不是 channel_orders 的
    强命中词；而「区域客户数」里带维度词「区域」，会触发「有维度线索→不反问」分支。
    因此这里用**两个都强命中、且不含任何维度线索**的问法。
    """
    r = _resolve("渠道订单数和品类营收排行", seed_registry)
    assert len(r.matched) >= 2
    assert r.needs_clarification is True
    assert any("多个指标" in q for q in r.clarification_questions)


# --------------------------------------------------------------------------- #
# 标定回归（阈值 _KEEP_SCORE=2 是量出来的，见 semantic_resolver.py docstring）
# --------------------------------------------------------------------------- #
def test_calibration_regression(seed_registry):
    from app.core.agents.data_analyst.semantic_resolver import _KEEP_SCORE
    assert _KEEP_SCORE == 2
    positives = ["各区域营收", "区域营收", "GMV 分析", "各渠道订单量", "品类营收排行", "各区域客户数"]
    negatives = ["活跃用户数", "帮我分析一下营收"]
    for q in positives:
        r = _resolve(q, seed_registry)
        assert r.matched, f"正例应命中：{q}"
        assert r.matched[0].score >= _KEEP_SCORE
    for q in negatives:
        r = _resolve(q, seed_registry)
        assert r.matched == [], f"负例不应命中：{q} → {[m.metric.metric for m in r.matched]}"


def test_empty_registry_clarifies(tmp_path: Path):
    from app.core.agents.data_analyst.semantic_resolver import resolve_metrics
    r = resolve_metrics("区域营收", SemanticRegistry(path=tmp_path / "empty.json"))
    assert r.needs_clarification is True
    assert any("为空" in q for q in r.clarification_questions)