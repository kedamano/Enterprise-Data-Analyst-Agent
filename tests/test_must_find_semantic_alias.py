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
