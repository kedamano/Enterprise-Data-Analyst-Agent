"""GROUND/01 + REPORT-FOLD/01：固定流水线报告数值护栏与 findings 回填。

真实 LLM 评测暴露的两个生产侧缺口：
1. 固定流水线 analyst 产出 0 findings 时，报告正文已有结论却无人回填；
2. 报告正文的无源大额数值只在 eval 侧被检查，生产侧仍原样交付。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.report_fold import (
    backfill_findings_from_report,
    extract_report_conclusions,
)
from app.core.agents.data_analyst.report_grounding import (
    PLACEHOLDER,
    apply_report_grounding_guard,
)
from app.core.agents.data_analyst.state import (
    AgentState,
    AnalysisResult,
    ToolResult,
)
from app.core.grounding import replace_number_tokens, ungrounded_numbers
from app.infrastructure.llm.router import reset_llm


def _state(report: str, rows: list[dict] | None = None) -> AgentState:
    st = AgentState(session_id="ground_guard", user_query="区域营收对比")
    st.context.objective = "区域营收对比"
    st.report = report
    if rows is not None:
        st.tool_results.append(ToolResult(
            step_id="s1", tool="sql_query", status="SUCCESS",
            output={"rows": rows},
        ))
    return st


def test_guard_replaces_ungrounded_large_number_and_discloses():
    st = _state(
        "# 区域营收报告\n\n华东营收 812,340 元，华南营收 1,245,000 元。",
        rows=[{"region": "华东", "revenue": 812340}],
    )
    result = apply_report_grounding_guard(st)

    assert result is not None
    assert result["ungrounded_numbers"] == ["1,245,000"]
    assert result["replaced"] == 1
    assert "1,245,000" not in st.report
    assert PLACEHOLDER in st.report
    assert "812,340" in st.report, "有出处的数字不得被误伤"
    assert "数据核验提示" in st.report
    assert st.metadata["report_grounding"]["ungrounded_numbers"] == ["1,245,000"]
    assert any("1,245,000" in w for w in st.metadata.get("warnings", []))
    assert ungrounded_numbers(st.report, st.tool_results, []) == []


def test_guard_keeps_grounded_report_unchanged():
    report = "# 区域营收报告\n\n华东营收 812,340 元。"
    st = _state(report, rows=[{"region": "华东", "revenue": 812340}])
    result = apply_report_grounding_guard(st)

    assert result is not None
    assert result["ungrounded_numbers"] == []
    assert result["replaced"] == 0
    assert st.report == report
    assert "数据核验提示" not in st.report


def test_guard_disabled_keeps_report(monkeypatch):
    s = get_settings()
    s.report_grounding_guard_enabled = False
    monkeypatch.setattr("app.config.get_settings", lambda: s)
    report = "# 报告\n\n华南营收 1,245,000 元。"
    st = _state(report, rows=[{"region": "华东", "revenue": 812340}])

    assert apply_report_grounding_guard(st) is None
    assert st.report == report
    assert "report_grounding" not in st.metadata


def test_replace_number_tokens_only_full_tokens():
    text, count = replace_number_tokens("1,245 与 1,245,000", ["1,245"], "X")
    assert text == "X 与 1,245,000"
    assert count == 1


def test_backfill_findings_from_report_shared_helper():
    st = _state(
        "# 报告\n\n## 核心发现\n\n- 华东营收最高\n- 华南增速最快\n\n"
        "## 明细\n\n足够长的正文说明文字用于通过定稿判定。"
    )
    assert backfill_findings_from_report(st, metadata_key="report_fold") is True
    assert [f.finding for f in st.analysis.findings] == ["华东营收最高", "华南增速最快"]
    assert st.metadata["report_fold"]["findings"] == 2
    assert st.metadata["report_fold"]["source"] == "report_body"


def test_extract_report_conclusions_ignores_non_conclusion_sections():
    body = (
        "# 报告\n\n## 结论摘要\n\n华东营收最高。\n\n"
        "## 关键发现\n\n### 1. 区域\n\n- 华南增速最快\n\n"
        "## 明细\n\n- 这里不是结论\n"
    )
    out = extract_report_conclusions(body)
    assert out[0] == "华东营收最高。"
    assert "华南增速最快" in out
    assert all("这里不是结论" not in s for s in out)


@pytest.fixture
def reporter_llm_env(monkeypatch):
    from app.core.agents.data_analyst import nodes

    s = get_settings()
    s.mock_llm = False
    s.llm_api_key = "test-key"
    # 全量套件里其它测试可能留下 mock 意图；直接固定 reporter 读到的 settings，
    # 确保 run_reporter 走 LLM 分支（_llm 已被 stub，不会真打上游）。
    monkeypatch.setattr("app.config.get_settings", lambda: s)
    monkeypatch.setattr(nodes, "get_settings", lambda: s)
    reset_llm()
    yield
    reset_llm()


def test_reporter_backfills_findings_and_guards_numbers(reporter_llm_env, monkeypatch):
    from app.core.agents.data_analyst import nodes

    report = (
        "# 区域营收报告\n\n## 核心发现\n\n"
        "- 华东营收最高（812,340 元）\n"
        "- 华南营收 1,245,000 元\n\n"
        "## 明细\n\n足够长的正文说明文字用于通过定稿判定。"
    )
    monkeypatch.setattr(nodes, "_llm", lambda *a, **k: report)
    st = _state("", rows=[{"region": "华东", "revenue": 812340}])
    st.analysis = AnalysisResult()

    out = nodes.run_reporter(st)

    assert out.analysis is not None and len(out.analysis.findings) >= 1
    assert out.metadata["report_fold"]["findings"] >= 1
    assert out.metadata["report_grounding"]["ungrounded_numbers"] == ["1,245,000"]
    assert "1,245,000" not in out.report
    assert PLACEHOLDER in out.report
    assert "812,340" in out.report
