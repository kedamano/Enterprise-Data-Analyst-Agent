# -*- coding: utf-8 -*-
"""Standard hand-off contract tests for the Multi-Agent Supervisor.

Covers:
- SubTask.to_contract() / contract_text() (7-element hand-off contract)
- plan_subtasks() fills every contract field (no empty fields, backward-compatible)
- summarize_subtask() deterministically distills an AgentState (no extra LLM)
- _merge_reports(): master_report carries only distilled summaries, full
  reports live in metadata["supervisor"]["full_reports"]
- Regression: single-sub-task path keeps original behavior (no distillation)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Ensure project root on path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
os.chdir(_PROJECT_ROOT)

from app.core.agents.data_analyst.state import (
    AgentState,
    AnalysisResult,
    ContextModel,
    Finding,
    PlanModel,
    PlanStep,
    ReflectionResult,
    TimeRange,
)
from app.core.agents.data_analyst.supervisor import (
    SubTask,
    SubTaskSummary,
    _merge_reports,
    _topological_bands,
    plan_subtasks,
    run_supervisor,
    summarize_subtask,
)

pytestmark = pytest.mark.quarantine

# QUAR/03：全量 ordering 污染（小组合/单跑全绿），下沉到 quarantine job 非阻塞跑。

CONTRACT_KEYS = {
    "identity",
    "objective",
    "scope",
    "constraints",
    "context",
    "output_format",
    "stop_condition",
}


def _make_state(
    n_steps: int = 3,
    dimensions=None,
    metrics=None,
    user_query: str = "对比华北 vs 华南 过去3个月的 营收、客单价、转化率，解释差异原因",
    with_time_range: bool = False,
) -> AgentState:
    dims = dimensions or ["华北", "华南"]
    mets = metrics or ["营收", "客单价"]
    steps = [
        PlanStep(
            id=f"step_{i}",
            objective=f"query metric {i}",
            action="sql_query",
            tool="sql_query",
        )
        for i in range(n_steps)
    ]
    ctx = ContextModel(
        objective=user_query,
        metrics=mets,
        dimensions=dims,
        constraints=["只用主源", "只读"],
    )
    if with_time_range:
        ctx.time_range = TimeRange(start="2026-08-01", end="2026-10-31", timezone="Asia/Shanghai")
    return AgentState(
        session_id="test-session-contract",
        user_query=user_query,
        context=ctx,
        plan=PlanModel(goal=user_query, steps=steps),
        mode="full",
    )


def _make_finished_sub_state(sub_id: str, title: str, objective: str) -> AgentState:
    """A sub-task result with enough analysis data to distill."""
    return AgentState(
        session_id=sub_id,
        user_query=title,
        status="FINISH",
        report=f"FULL REPORT {sub_id}: 华北营收环比增长12%，客单价提升5%。",
        analysis=AnalysisResult(
            metrics=[
                {"metric": "营收", "value": "12%", "period": "环比"},
                {"metric": "客单价", "value": 520.0, "unit": "元"},
            ],
            findings=[
                Finding(
                    finding=f"{title} 的关键发现：营收环比增长12%",
                    evidence=[
                        {"source": "sql_query", "metric": "营收", "value": "12%"},
                        {"source": "sql_query", "metric": "客单价", "value": 520.0},
                    ],
                    confidence=0.9,
                )
            ],
            limitations=["样本量有限，未做显著性检验"],
        ),
        reflection=ReflectionResult(confidence=0.85),
    )
# --------------------------------------------------------------------------- #
# 1. to_contract() / contract_text()
# --------------------------------------------------------------------------- #
def test_to_contract_has_all_seven_elements():
    sub = SubTask(
        sub_id="sub_0",
        title="华北营收分析",
        query="分析华北营收",
        objective="分析华北营收表现",
        metrics=["营收"],
        dimensions=["华北"],
        identity="华北营收分析员",
        scope="只分析华北维度下的营收指标",
        constraints=["只读", "只用主源"],
        context=["父目标: 对比华北 vs 华南"],
        output_format={"report": "markdown", "metrics": ["数值结论"]},
        stop_condition=["拿到 1 条可溯源结论即停"],
    )
    contract = sub.to_contract()
    assert set(contract.keys()) == CONTRACT_KEYS
    assert contract["identity"] == "华北营收分析员"
    assert contract["objective"] == "分析华北营收表现"
    assert contract["scope"]
    assert contract["constraints"] == ["只读", "只用主源"]
    assert contract["context"] == ["父目标: 对比华北 vs 华南"]
    assert contract["output_format"]["report"] == "markdown"
    assert contract["stop_condition"] == ["拿到 1 条可溯源结论即停"]


def test_contract_text_renders_readable():
    sub = SubTask(
        sub_id="sub_0",
        title="华北营收分析",
        query="分析华北营收",
        objective="分析华北营收表现",
        metrics=["营收"],
        dimensions=["华北"],
        identity="华北营收分析员",
        scope="只分析华北维度下的营收指标",
        constraints=["只读"],
        context=["父目标: 对比华北 vs 华南"],
        output_format={"report": "markdown"},
        stop_condition=["拿到 1 条可溯源结论即停"],
    )
    text = sub.contract_text()
    assert "子任务契约" in text
    assert "华北营收分析员" in text
    assert "只读" in text
    assert '"report": "markdown"' in text
    assert "父目标" in text
    assert "可溯源" in text


def test_contract_defaults_keep_backward_compat():
    """Old-style SubTask construction (no contract fields) still works."""
    sub = SubTask(
        sub_id="sub_9",
        title="旧式子任务",
        query="q",
        objective="o",
        metrics=["营收"],
        dimensions=["华北"],
    )
    assert sub.identity == ""
    assert sub.scope == ""
    assert sub.constraints == []
    assert sub.context == []
    assert sub.output_format == {}
    assert sub.stop_condition == []
    contract = sub.to_contract()
    assert set(contract.keys()) == CONTRACT_KEYS
    assert contract["identity"] == ""
    # contract_text stays renderable even with empty fields
    assert "子任务契约 sub_9" in sub.contract_text()
# --------------------------------------------------------------------------- #
# 2. plan_subtasks() fills every contract field
# --------------------------------------------------------------------------- #
def test_plan_subtasks_fills_contract_fields():
    state = _make_state(
        n_steps=3,
        dimensions=["华北", "华南"],
        metrics=["营收", "客单价"],
        with_time_range=True,
    )
    subtasks = plan_subtasks(state, max_subtasks=4)
    assert len(subtasks) >= 2
    for sub in subtasks:
        contract = sub.to_contract()
        assert set(contract.keys()) == CONTRACT_KEYS
        assert contract["identity"], f"{sub.sub_id} identity 为空"
        assert contract["objective"], f"{sub.sub_id} objective 为空"
        assert contract["scope"], f"{sub.sub_id} scope 为空"
        assert contract["constraints"], f"{sub.sub_id} constraints 为空"
        assert contract["context"], f"{sub.sub_id} context 为空"
        assert contract["output_format"], f"{sub.sub_id} output_format 为空"
        assert contract["stop_condition"], f"{sub.sub_id} stop_condition 为空"
        # 父级上下文被携带：时间范围应进入 context
        assert any("2026-08-01" in c for c in contract["context"])
        # 父级 constraints 透传
        assert "只用主源" in contract["constraints"]


def test_make_single_subtask_also_fills_contract():
    """Even the single-sub-task fallback path fills the contract."""
    state = _make_state(
        n_steps=1,
        dimensions=["华北"],
        metrics=["营收"],
        user_query="查询华北地区上月营收",
    )
    (sub,) = plan_subtasks(state)
    contract = sub.to_contract()
    assert set(contract.keys()) == CONTRACT_KEYS
    assert contract["identity"]
    assert contract["objective"]
    assert contract["scope"]
    assert contract["constraints"]
    assert contract["context"]
    assert contract["output_format"]
    assert contract["stop_condition"]
# --------------------------------------------------------------------------- #
# 3. summarize_subtask() deterministic distillation
# --------------------------------------------------------------------------- #
def test_summarize_subtask_extracts_fields():
    sub = SubTask(
        sub_id="sub_0",
        title="华北营收分析",
        query="分析华北营收",
        objective="分析华北营收表现",
        metrics=["营收"],
        dimensions=["华北"],
    )
    state = _make_finished_sub_state("sub_0", "华北营收分析", "分析华北营收表现")
    summary = summarize_subtask(state, sub)
    assert isinstance(summary, SubTaskSummary)
    assert summary.sub_id == "sub_0"
    assert summary.title == "华北营收分析"
    assert summary.status == "FINISH"
    assert summary.objective == "分析华北营收表现"
    # key_findings from analysis.findings
    assert any("关键发现" in f for f in summary.key_findings)
    # metrics from analysis.metrics
    assert any(m.get("metric") == "营收" for m in summary.metrics)
    # limitations from analysis.limitations
    assert summary.limitations == ["样本量有限，未做显著性检验"]
    # evidence_count = sum of finding evidence
    assert summary.evidence_count == 2
    # confidence from reflection
    assert summary.confidence == pytest.approx(0.85)


def test_summarize_subtask_no_reflection_falls_back_to_findings():
    sub = SubTask(sub_id="sub_0", title="t", query="q", objective="o")
    state = AgentState(
        session_id="sub_0",
        status="FINISH",
        analysis=AnalysisResult(
            findings=[
                Finding(finding="f1", confidence=0.8),
                Finding(finding="f2", confidence=0.4),
            ]
        ),
    )
    summary = summarize_subtask(state, sub)
    assert summary.evidence_count == 0
    assert summary.confidence == pytest.approx(0.6)
# --------------------------------------------------------------------------- #
# 4. _merge_reports(): distillation only in master, full reports in metadata
# --------------------------------------------------------------------------- #
def test_merge_reports_uses_summary_not_full_report():
    subtasks = [
        SubTask(
            sub_id="sub_0",
            title="华北营收分析",
            query="分析华北营收",
            objective="分析华北营收表现",
            metrics=["营收"],
            dimensions=["华北"],
            identity="分析员A",
            scope="只分析华北营收",
            constraints=["只读"],
            context=["父目标: 对比华北 vs 华南"],
            output_format={"report": "markdown"},
            stop_condition=["拿 1 条可溯源结论即停"],
        ),
        SubTask(
            sub_id="sub_1",
            title="华南营收分析",
            query="分析华南营收",
            objective="分析华南营收表现",
            metrics=["营收"],
            dimensions=["华南"],
            identity="分析员B",
            scope="只分析华南营收",
            constraints=["只读"],
            context=["父目标: 对比华北 vs 华南"],
            output_format={"report": "markdown"},
            stop_condition=["拿 1 条可溯源结论即停"],
        ),
    ]
    results = {
        sub.sub_id: _make_finished_sub_state(sub.sub_id, sub.title, sub.objective)
        for sub in subtasks
    }
    bands = _topological_bands(subtasks)
    master, meta = _merge_reports(results, subtasks, bands, 123.0)

    # master_report 不含全量报告的原始文本
    assert "FULL REPORT sub_0" not in master
    assert "FULL REPORT sub_1" not in master
    # master_report 含蒸馏摘要：标题 + 关键发现 + 指标 + 局限
    assert "华北营收分析" in master
    assert "关键发现" in master
    assert "营收环比增长12%" in master
    assert "客单价" in master
    assert "局限" in master
    assert "置信度" in master
    # metadata 里有全量报告 + 契约
    full = meta["full_reports"]
    assert full["sub_0"]["full_report"].startswith("FULL REPORT sub_0")
    assert full["sub_1"]["full_report"].startswith("FULL REPORT sub_1")
    assert set(full["sub_0"]["contract"].keys()) == CONTRACT_KEYS
    assert meta["total_subtasks"] == 2


def test_merge_reports_failed_subtask_isolated():
    """失败子任务不污染其它子任务摘要，也不进全量文本流。"""
    subtask_ok = SubTask(sub_id="sub_0", title="华北营收分析", query="q", objective="o")
    subtask_bad = SubTask(sub_id="sub_1", title="华南营收分析", query="q", objective="o")
    ok_state = _make_finished_sub_state("sub_0", "华北营收分析", "o")
    bad_state = AgentState(
        session_id="sub_1",
        status="ERROR",
        error="mock SQL 失败",
        report="子任务 sub_1 执行失败: mock SQL 失败",
    )
    master, meta = _merge_reports(
        {"sub_0": ok_state, "sub_1": bad_state},
        [subtask_ok, subtask_bad],
        _topological_bands([subtask_ok, subtask_bad]),
        5.0,
    )
    assert "失败" in master
    assert "mock SQL 失败" in master
    # 好子任务摘要仍在
    assert "华北营收分析" in master
    assert "关键发现" in master
    # 好子任务的全量报告进 metadata，坏子任务也记录
    assert meta["full_reports"]["sub_0"]["full_report"].startswith("FULL REPORT sub_0")
    assert meta["full_reports"]["sub_1"]["status"] == "ERROR"
# --------------------------------------------------------------------------- #
# 5. Regression: single sub-task path keeps original behavior
# --------------------------------------------------------------------------- #
def test_run_supervisor_single_subtask_fallback_unchanged():
    """单任务路径不蒸馏：run_supervisor 直接返回 parent_state。"""
    state = _make_state(
        n_steps=1,
        dimensions=["华北"],
        metrics=["营收"],
        user_query="查询华北地区上月营收",
    )
    result = run_supervisor(state)
    assert result is state
    assert "supervisor" not in result.metadata  # 从未走 merge/蒸馏路径


def test_run_supervisor_master_uses_summary_not_full_report():
    """端到端：两个子任务跑完后 master 只含摘要，全量在 metadata。"""
    state = _make_state(
        n_steps=3,
        dimensions=["华北", "华南"],
        metrics=["营收"],
        user_query="对比华北 vs 华南 的营收表现",
    )
    # 全量文本含「仅全量报告才有」的细节（分月明细），蒸馏摘要不含它
    full_texts = {
        "sub_0": "FULL-REPORT-华北 环比增长12% 分月明细见附录500行",
        "sub_1": "FULL-REPORT-华南 环比下降3% 分月明细见附录500行",
    }

    def fake_pipeline(parent, subtask):
        txt = full_texts[subtask.sub_id]
        return AgentState(
            session_id=subtask.sub_id,
            user_query=subtask.query,
            status="FINISH",
            report=txt,
            analysis=AnalysisResult(
                metrics=[{"metric": "营收", "value": "环比+12%"}],
                findings=[Finding(finding=f"{subtask.title} 关键发现：环比变化确定")],
            ),
            reflection=ReflectionResult(confidence=0.7),
        )

    subtasks = [
        SubTask(
            sub_id="sub_0",
            title="华北营收分析",
            query="分析华北营收",
            objective="华北营收分析",
            metrics=["营收"],
            dimensions=["华北"],
        ),
        SubTask(
            sub_id="sub_1",
            title="华南营收分析",
            query="分析华南营收",
            objective="华南营收分析",
            metrics=["营收"],
            dimensions=["华南"],
        ),
    ]
    with patch(
        "app.core.agents.data_analyst.supervisor.plan_subtasks",
        return_value=subtasks,
    ), patch(
        "app.core.agents.data_analyst.supervisor._run_subtask_pipeline",
        side_effect=fake_pipeline,
    ):
        result = run_supervisor(state)

    assert result.status == "FINISH"
    # master_report 不含全量文本（含细节句）
    assert "FULL-REPORT-华北" not in result.report
    assert "FULL-REPORT-华南" not in result.report
    assert "附录500行" not in result.report
    # master_report 含蒸馏关键发现
    assert "关键发现" in result.report
    # metadata 保存全量报告
    meta = result.metadata["supervisor"]
    assert meta["full_reports"]["sub_0"]["full_report"] == "FULL-REPORT-华北 环比增长12% 分月明细见附录500行"
    assert meta["full_reports"]["sub_1"]["full_report"] == "FULL-REPORT-华南 环比下降3% 分月明细见附录500行"


def test_contract_is_injected_into_subtask_query():
    """**契约必须真的进入子任务的 user_query** —— 只存 metadata 等于死的。"""
    from app.core.agents.data_analyst.supervisor import (
        _build_sub_state,
        _make_single_subtask,
        plan_subtasks,
    )
    from app.core.agents.data_analyst.state import (
        AgentState,
        ContextModel,
        PlanModel,
        PlanStep,
    )

    st = AgentState(session_id="s", user_query="对比华北与华南的营收和订单数")
    st.context = ContextModel(objective="对比两区域", metrics=["营收", "订单数"],
                              dimensions=["华北", "华南"])
    st.plan = PlanModel(goal="对比",
                        steps=[PlanStep(id=f"s{i}", objective="o", action="a",
                                        tool="sql_query") for i in range(4)])
    subs = plan_subtasks(st)
    assert len(subs) >= 2

    sub_state = _build_sub_state(st, subs[0])
    q = sub_state.user_query
    assert "子任务契约" in q, f"子任务 query 未含契约正文：{q[:200]}"
    assert subs[0].identity in q
    assert "只分析" in q or "不跨维度" in q, "scope 未进 query"
    assert "拿到 1 条可溯源结论即停" in q, "stop_condition 未进 query"


def test_single_subtask_path_unchanged():
    """单任务路径（回退主流水线）不应被契约注入影响。"""
    from app.core.agents.data_analyst.supervisor import _make_single_subtask
    from app.core.agents.data_analyst.state import AgentState, ContextModel

    st = AgentState(session_id="s", user_query="营收多少")
    st.context = ContextModel(objective="查营收")
    sub = _make_single_subtask(st, ["营收"], [])
    assert sub.sub_id == "sub_0"
    assert sub.query == st.user_query, "单任务应保持原 query"
