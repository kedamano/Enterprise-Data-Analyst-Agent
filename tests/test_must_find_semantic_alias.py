"""EVAL-SEMANTIC/01: must_find semantic alias, avoid real LLM synonym false-negative.

Real LLM uses Chinese business concepts (e.g. "region" as "region/華東") while golden
assertions check literal words such as "地區". This module pins the narrow alias used by
both eval assertion paths so the two sides agree without loosening strict matching.
"""

from app.eval import golden
from app.eval import judge
from app.eval import runner


def test_region_alias_matches_semantics():
    assert golden.must_find_hit("地区", "按区域下钻分析营收") is True
    assert golden.must_find_hit("地区", "华北地区营收下滑原因") is True
    assert golden.must_find_hit("地区", "华东与华南表现对比") is True


def test_region_alias_does_not_match_unrelated():
    assert golden.must_find_hit("地区", "按产品与渠道下钻") is False
    assert golden.must_find_hit("地区", "分析客户复购率") is False


def test_literal_token_still_strict():
    assert golden.must_find_hit("产品", "按产品维度下钻") is True
    assert golden.must_find_hit("产品", "按渠道维度下钻") is False
    assert golden.must_find_hit("渠道", "渠道与产品交叉") is True
    assert golden.must_find_hit("渠道", "只按产品下钻") is False


def test_alias_is_case_insensitive_for_non_chinese():
    assert golden.must_find_hit("region", "REGION revenue") is True
    assert golden.must_find_hit("region", "product revenue") is False


def test_judge_rubric_uses_alias_coverage():
    case = golden.GoldenCase(id="q", query="q", must_find=("地区", "产品"))
    verdict = judge.judge_offline_rubric(case, "按区域与产品维度分析", "")
    assert "must_find 覆盖 2/2" in verdict.rationale
    assert verdict.score >= 0.5


def test_runner_assertion_uses_alias_hit():
    assert runner.must_find_hit("地区", "按区域下钻") is True
    assert runner.must_find_hit("产品", "按产品下钻") is True
    assert runner.must_find_hit("产品", "按渠道下钻") is False


def test_layered_analysis_aliases_match_simpson_grouping():
    """r_simpson_check: 真实报告用「分组/拆分/子组」表达分层分析，字面「分层」缺失会假红。

    辛普森悖论的核心是"按子群/分层对照"。模型报告用「按渠道、产品、地区拆分对比」
    +「分组检查」「没有任何子组」等措辞，业务语义等价于「分层」，但字面不同。
    这里钉住窄同义集，避免把"做了分层分析"误判成"没命中"。
    """
    # 等价措辞 → 命中
    assert golden.must_find_hit("分层", "按渠道、产品、地区拆分对比 H1 → H2") is True
    assert golden.must_find_hit("分层", "分组检查：下降是普遍性的") is True
    assert golden.must_find_hit("分层", "没有任何子组出现足以支撑显著提升") is True
    # 不相关措辞 → 不命中（窄同义集，不把近义词全放开）
    assert golden.must_find_hit("分层", "仅凭总量指标判断优化成功") is False
    assert golden.must_find_hit("分层", "口径不一致导致无法验证转化率定义") is False
