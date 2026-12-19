"""ACCEPT-03：验收门禁误报率 / 漏报率离线校准（GATE-BLOCK/01 前置证据）。

背景（第六轮结论）：纯 frozen 20 用例全是正常场景，``gate_triggered=0``，
误报率分母为 0，永远测不出来——这是 acceptance_gate 只能停留在"披露"层、
不敢收紧到 BLOCK 的根因。

本模块构造一批**会触发 gate 的对抗快照**，让误报率/漏报率真正可测。
四态口径（与 ``acceptance_gate_recheck`` 严格对齐）：

- **真阳性 TP**：gate 判 failed，复核也无出处 → gate 判对了。
- **真阴性 TN**：gate 判 pass，复核也有出处 → gate 判对了。
- **真误报 FP**：gate 判 failed，但复核后数值其实有出处 → gate 判错了。
- **漏报 FN**：gate 判 pass，但存在查无出处的数值 → gate 漏掉了。

关键结构发现（探针实测）：gate 的 ``resolve_sql_source`` 只认
``tool in {sql_query, freeform}`` 的 SUCCESS 步骤；而复核的 ``_value_grounded``
出处索引来自**任意 SUCCESS 工具输出**。二者口径差异产生真误报：
**evidence.sql_id 指向 SUCCESS 的非 SQL 工具步骤（如 dataset_profile）、
且 value 真在其输出里** → gate 判 failed，复核判有出处。

零 LLM key，纯函数重放，CI 可跑。``switch_matrix(suite="calibration")`` 消费本模块。
"""
from __future__ import annotations

from typing import Any

from app.core.agents.data_analyst.acceptance_gate import audit_findings
from app.core.agents.data_analyst.state import Evidence, Finding, ToolResult
from app.eval.runner import acceptance_gate_recheck


def _step(step_id: str, tool: str, rows: list[dict], status: str = "SUCCESS") -> ToolResult:
    return ToolResult(
        step_id=step_id, tool=tool, status=status,
        input={"sql": "SELECT 营收 FROM t"} if tool == "sql_query" else {},
        output={"rows": rows, "row_count": len(rows)},
    )


def _finding(text: str, value: Any, sql_id: str | None) -> Finding:
    return Finding(finding=text, evidence=[Evidence(value=value, sql_id=sql_id)])


# --- 对抗快照批次：每条 = (结果集, findings)，可重放、零 key ---

def snapshot_true_positive():
    """TP：编造数字 + sql_id 悬空 → gate 判 failed 正确，复核也无出处。"""
    results = [_step("step_3", "sql_query", [{"区域": "华东", "营收": 100}])]
    findings = [_finding("编造的大数", 999999, "step_missing")]
    return results, findings


def snapshot_true_negative():
    """TN：数字真的在 SUCCESS sql_query 输出里 → gate pass 正确。"""
    results = [_step("step_3", "sql_query", [{"营收": 1245000}])]
    findings = [_finding("华东营收", 1245000, "step_3")]
    return results, findings


def snapshot_false_positive():
    """FP：sql_id 指向 SUCCESS 非 SQL 工具（dataset_profile）、value 在其输出里
    → gate 判 failed（tool 口径），复核判有出处（任意工具口径）→ 真误报。"""
    results = [
        _step("step_1", "schema_search", []),
        _step("step_2", "dataset_profile", [{"营收": 1245000}]),
        _step("step_3", "sql_query", [{"区域": "华东", "营收": 100}]),
    ]
    findings = [_finding("营收 124.5 万", 1245000, "step_2")]
    return results, findings


def snapshot_false_negative():
    """FN：编造数字 + 写有效 sql_id（step_3 输出里没这个数）→ gate 判 pass
    （resolve_sql_source 存在即过），复核抓出查无出处 → 漏报。"""
    results = [_step("step_3", "sql_query", [{"区域": "华东"}, {"区域": "华南"}])]
    findings = [_finding("华东营收", 1245000, "step_3")]
    return results, findings


def classify(results, findings, any_tool: bool = False,
             strict: bool = False) -> dict:
    """对一条快照跑 gate + 复核，归入 TP/TN/FP/FN 四态。

    ``any_tool`` / ``strict`` 透传给 gate，用于验证两条修复对误报/漏报的实际影响。
    """
    audit = audit_findings(findings, results, strict=strict, any_tool=any_tool)
    re = acceptance_gate_recheck(audit, results, findings)
    gate_failed = re["gate_failed"] > 0
    if gate_failed:
        label = "FP" if re["false_positive"] else "TP"
    else:
        label = "FN" if re["false_negative"] else "TN"
    return {"label": label, "audit": audit, "recheck": re}


def adversarial_batch() -> list[tuple[str, tuple]]:
    """四态对抗快照批次：每条 = (名称, (结果集, findings))。"""
    return [
        ("true_positive_fabricated_dangling_id", snapshot_true_positive()),
        ("true_negative_grounded_sql", snapshot_true_negative()),
        ("false_positive_non_sql_tool_source", snapshot_false_positive()),
        ("false_negative_valid_id_value_absent", snapshot_false_negative()),
    ]


def calibrate(batch: list[tuple[str, tuple]] | None = None,
              any_tool: bool = False, strict: bool = False) -> dict:
    """对快照批次算误报率/漏报率（零 key、可重放）。

    ``any_tool`` / ``strict`` 模拟 gate 的两条修复；返回的 ``rows`` 含每条快照的
    四态标签，``counts`` 为 TP/TN/FP/FN 计数。
    """
    batch = batch if batch is not None else adversarial_batch()
    rows: list[dict] = []
    counts = {"TP": 0, "TN": 0, "FP": 0, "FN": 0}
    for name, (results, findings) in batch:
        out = classify(results, findings, any_tool=any_tool, strict=strict)
        counts[out["label"]] += 1
        rows.append({"name": name, "label": out["label"],
                     "gate_failed": out["recheck"].get("gate_failed", 0),
                     "false_positive": out["recheck"].get("false_positive", False),
                     "false_negative": out["recheck"].get("false_negative", False)})
    gate_triggered = counts["TP"] + counts["FP"]  # gate 判 failed 的总数 = 分母
    fp_rate = (round(counts["FP"] / gate_triggered, 3)
               if gate_triggered else None)
    gate_passed = counts["TN"] + counts["FN"]  # gate 判 pass 的总数 = 漏报分母
    fn_rate = (round(counts["FN"] / gate_passed, 3) if gate_passed else None)
    return {
        "rows": rows,
        "counts": counts,
        "gate_triggered": gate_triggered,
        "gate_passed": gate_passed,
        "false_positive_rate": fp_rate,
        "false_negative_rate": fn_rate,
    }
