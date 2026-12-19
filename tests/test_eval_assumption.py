"""ASSUMPTION/01 有界假设测算 + SUPERVISOR-EVIDENCE/01 证据回填契约测试。

钉住真实 eval 里发现的两条误报/漏报：
- a_region_revenue_by_name：报告写「若把单均营收拉到区域中位 450 元左右，
  境外营收可提升约 1,220 万元」，证据在同一行（450.06 / 70,786 /
  19,636,097.81），合法假设测算不能判幻觉。
- 真编造的大额数字（如 9,999 万元）仍必须判无出处。
- r_anomaly：子任务真实查出的数字必须能回溯到子 SQL（证据 + 工具结果并入主 state）。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.core.agents.data_analyst import agent_loop
from app.core.agents.data_analyst.state import AgentState
from app.eval.runner import ungrounded_numbers


def _result(rows: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(status="SUCCESS", output={"rows": rows})


def test_assumption_measurement_accepts_derived_uplift():
    # loop_s8 真实行的精简版：境外单均 277.4、订单 70,786、营收 19,636,097.81；
    # 西部单均 450.06 是"区域中位"。
    tr = _result([
        {"region_name": "西部", "revenue_per_order": 450.06,
         "total_orders": 72629, "total_revenue": 32687118.56},
        {"region_name": "境外", "revenue_per_order": 277.4,
         "total_orders": 70786, "total_revenue": 19636097.81},
    ])
    report = "若把单均营收拉到区域中位 450 元左右，营收可分别提升约 1,220 万元。"
    assert ungrounded_numbers(report, [tr], []) == []


def test_assumption_measurement_still_rejects_fabrication():
    tr = _result([
        {"region_name": "西部", "revenue_per_order": 450.06,
         "total_orders": 72629, "total_revenue": 32687118.56},
        {"region_name": "境外", "revenue_per_order": 277.4,
         "total_orders": 70786, "total_revenue": 19636097.81},
    ])
    # 假设路径开启（报告写明乘数 450、证据里 450.06 在同一行）时，
    # 合法的 1,220 测算应放行，但同一报告里凭空写出的 9,999 仍必须判红。
    report = (
        "若把单均营收拉到区域中位 450 元左右，营收可分别提升约 1,220 万元，"
        "另有 9,999 万元凭空值。"
    )
    assert ungrounded_numbers(report, [tr], []) == ["9,999"]


def test_assumption_measurement_requires_named_multiplier():
    # 乘数门（MULTIPLIER/01）：报告里没写明乘数（450）时，该行测算不得兜住编造值。
    tr = _result([
        {"region_name": "境外", "revenue_per_order": 277.4,
         "total_orders": 70786, "total_revenue": 19636097.81},
    ])
    report = "境外营收可分别提升约 1,220 万元。"
    assert ungrounded_numbers(report, [tr], []) == ["1,220"]


def test_assumption_measurement_rejects_negative_uplift():
    tr = _result([
        {"total_orders": 70786, "total_revenue": 19636097.81},
    ])
    # 450 × 70,786 − 19,636,097.81 > 0；用 1 × 70,786 − 19,636,097.81 < 0 不会产出。
    report = "若按 m×订单−营收 复算，1,000 万元 不是任何合法假设测算。"
    assert "1,000" in ungrounded_numbers(report, [tr], [])


def test_supervisor_fold_carries_evidence_and_tool_results():
    sub_tr = {"step_id": "s1", "tool": "sql_query", "status": "SUCCESS",
              "output": {"rows": [{"anomaly_revenue": 6937}]}}
    rep = {
        "sub_0": {
            "title": "异常定位",
            "status": "FINISH",
            "full_report": "# 异常定位报告\n\n各区域营收分布已复核，明细见附表。",
            "contract": {},
            "findings": [{
                "finding": "营收异常 6,937",
                "confidence": 0.8,
                "evidence": [{"sql_id": "s1", "value": 6937, "note": "sql"}],
            }],
            "tool_results": [sub_tr],
        },
    }
    state = AgentState(
        session_id="t", user_query="q",
        report="# 最终报告\n\n## 核心结论\n营收异常 6,937。\n\n## 明细\n见附表。",
        metadata={"supervisor": {"full_reports": rep}},
    )
    # 走真实交付入口：先合并 supervisor 证据，报告正文回填作为兜底
    assert agent_loop._delivery_reflection_gate(state) == "proceed"
    assert state.metadata.get("agent_loop_supervisor_fold", {}).get("findings") == 1
    assert len(state.analysis.findings) == 1
    ev = state.analysis.findings[0].evidence[0]
    assert ev.sql_id == "s1" and ev.value == 6937
    assert [t.step_id for t in state.tool_results] == ["s1"]
    assert state.tool_results[0].output["rows"] == [{"anomaly_revenue": 6937}]


def test_supervisor_fold_renames_conflicting_step_id():
    rep = {
        "sub_0": {
            "title": "A", "status": "FINISH", "full_report": "", "contract": {},
            "findings": [{
                "finding": "X 1",
                "confidence": 0.8,
                "evidence": [{"sql_id": "s1", "value": 1, "note": ""}],
            }],
            "tool_results": [{"step_id": "s1", "tool": "sql_query",
                              "status": "SUCCESS",
                              "output": {"rows": [{"v": 1}]}}],
        },
    }
    state = AgentState(
        session_id="t", user_query="q",
        tool_results=[agent_loop_tool("s1")],
        metadata={"supervisor": {"full_reports": rep}},
    )
    assert agent_loop._merge_supervisor_findings(state) is True
    step_ids = [t.step_id for t in state.tool_results]
    assert step_ids == ["s1", "sub_0__s1"]
    assert state.analysis.findings[0].evidence[0].sql_id == "sub_0__s1"


def agent_loop_tool(step_id: str):
    from app.core.agents.data_analyst.state import ToolResult

    return ToolResult(step_id=step_id, tool="sql_query", status="SUCCESS",
                      output={"rows": [{"v": 0}]})
