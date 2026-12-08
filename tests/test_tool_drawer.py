"""TOOL/01：Tool Drawer 工具渐进披露测试。

覆盖：① 核心工具常驻；② 条件工具命中关键词时上桌；③ 条件工具未命中时收起；
④ 非条件非核心工具原样保留；⑤ 空查询条件工具全部收起；⑥ 开关默认关；
⑦ drawer_report 返回 None 当没有工具被收起；⑧ drawer_report 有收起时返回正确结构。
"""
from __future__ import annotations

from app.core.agents.data_analyst.tool_drawer import (
    CONDITIONAL_TOOLS,
    CORE_TOOLS,
    drawer_report,
    open_drawer,
)


ALL_TOOLS = [
    "schema_search", "knowledge_search", "dataset_profile",
    "sql_query", "freeform", "python_analysis", "visualization", "image_analyze",
]


# ---------------------------------------------------------------------------
# open_drawer 纯函数
# ---------------------------------------------------------------------------

def test_core_tools_always_present():
    """核心工具无论查询怎么写都保留。"""
    result = open_drawer("随便什么查询", ALL_TOOLS)
    for t in CORE_TOOLS:
        assert t in result, f"核心工具 {t} 不应被 drawer 收起"


def test_conditional_tool_kept_when_keyword_hits():
    """命中关键词的条件工具保留。"""
    result = open_drawer("画一个柱状图看趋势", ALL_TOOLS)
    assert "visualization" in result


def test_conditional_tool_collapsed_when_no_keyword():
    """未命中关键词的条件工具被收起。"""
    result = open_drawer("查一下上月销售额", ALL_TOOLS)
    assert "visualization" not in result
    assert "python_analysis" not in result


def test_python_analysis_kept_on_stats_keyword():
    """python_analysis 在命中统计/检验关键词时保留。"""
    result = open_drawer("做显著性检验", ALL_TOOLS)
    assert "python_analysis" in result


def test_non_drawer_tool_passthrough():
    """image_analyze 既不在 CORE 也不在 CONDITIONAL，drawer 不动它。"""
    result = open_drawer("查一下数据", ALL_TOOLS)
    assert "image_analyze" in result


def test_empty_query_collapses_all_conditional():
    """空查询：所有条件工具都收起，只剩 CORE + 非 drawer 工具。"""
    result = open_drawer("", ALL_TOOLS)
    drawer_names = set(CONDITIONAL_TOOLS)
    for t in drawer_names:
        assert t not in result
    for t in CORE_TOOLS:
        assert t in result


def test_deduplicates_input():
    """输入有重复时输出去重。"""
    result = open_drawer("画图", ["sql_query", "sql_query", "visualization"])
    assert result.count("sql_query") == 1
    assert result.count("visualization") == 1


def test_preserves_order():
    """输出保持输入顺序。"""
    inp = ["schema_search", "sql_query", "freeform", "visualization", "image_analyze"]
    result = open_drawer("画图", inp)
    assert result == inp  # "画图" 命中 visualization，其余全保留


# ---------------------------------------------------------------------------
# drawer_report 观测
# ---------------------------------------------------------------------------

def test_drawer_report_none_when_nothing_collapsed():
    """没有工具被收起时返回 None。"""
    r = drawer_report("画图并做检验", ALL_TOOLS)
    assert r is None


def test_drawer_report_returns_collapsed_list():
    """有收起时返回 collapsed 列表。"""
    r = drawer_report("查销售额", ALL_TOOLS)
    assert r is not None
    assert "visualization" in r["collapsed"]
    assert "python_analysis" in r["collapsed"]


def test_drawer_report_triggered_shows_keyword():
    """triggered 字段记录命中的关键词。"""
    r = drawer_report("画柱状图", ALL_TOOLS)
    assert r is not None
    assert "visualization" in r["triggered"]
    assert len(r["triggered"]["visualization"]) > 0


# ---------------------------------------------------------------------------
# 开关接入（config flag 默认关）
# ---------------------------------------------------------------------------

def test_config_flag_default_off():
    from app.config import get_settings
    assert get_settings().tool_drawer_enabled is False
