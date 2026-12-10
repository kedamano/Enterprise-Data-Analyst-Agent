"""ACCEPT/01：验收证据门禁 —— Analyst 出口对每条 finding 的**验收**判定。

断在哪：``sources.unresolved_numeric_claims`` 已经能列出"哪些数值 evidence 没溯源"，
但它**只返回字符串列表**——Reflection 看不到结构化结果、Reporter 也不主动披露，
线上出问题时只能靠翻日志。借鉴 dsh 生态 ``bpc-oss/dsh-verification`` 的验收思路：
**每条 finding 的数值证据都必须能 resolve 到一次 SUCCESS 的 sql_query**，否则视为
未验收，落到 metadata + quality_notes 强制可见。

与 E1 溯源的关系：
- ``trace_coverage`` / ``unresolved_numeric_claims``：**统计口径**（用于指标 / 报表）。
- 本模块：**验收口径**（用于 Reflection 决策 / 强制披露），复用同一 ``resolve_sql_source``
  底层判定，不会出现两套真值。

三条纪律（与本仓库其它接入一致）：
- **纯函数**：不花 LLM、不发新查询，只消费 ``state.analysis.findings`` + ``state.tool_results``。
- **fail-open**：门禁故障只记 metadata，绝不打断流水线（``run_acceptance_gate`` 内 try/except 兜底）。
- **默认关**：``acceptance_gate_enabled=False``，避免误伤老数据；开启后 Reflection 的
  ``quality_notes`` 会看到缺口。

metadata 落点：``state.metadata["acceptance_gate"]`` =
``{"total": N, "passed": M, "failed": [...], "coverage": 0.85}``。
"""
from __future__ import annotations

import logging
from typing import Any

from ...grounding import step_value_index, value_match_kind
from .sources import resolve_sql_source, resolve_step_source

from ...grounding import numeric_constituents

logger = logging.getLogger("da.acceptance_gate")


def audit_findings(findings: list[Any], tool_results: list[Any],
                   strict: bool = False, any_tool: bool = False) -> dict:
    """对 findings 跑验收审计。返回结构化结果，**不抛异常**。

    语义边界：**零 finding 时** ``coverage`` 为 ``None``（未定义），**不是 1.0**——
    把"没跑分析"报成"全部通过"是自欺，与 ``trace_coverage`` 同一纪律。

    strict 等级（``acceptance_gate_strict_value_grounded=True``）：数值 claim 除了要有
    能 resolve 到 SUCCESS sql_query 的 ``sql_id``，其 ``value`` 还必须逐字出现在该步骤
    输出里——堵住"编造数字 + 挂真实 sql_id"的漏报（ACCEPT-03 的 FN 形态）。

    any-tool 口径（``acceptance_gate_any_tool_source=True``）：修 FP 根因——gate 与 eval
    复核改用**同一出处定义**（任意 SUCCESS 工具步骤），消除"数值在非 SQL 工具输出里、
    gate 却判 failed"的纯口径误报（fp_rate=0.5 的来源）。

    **constituent 粒度（E2）**：一条 ``evidence.value`` 常是复合串
    （``"33,588 vs 34,452"``、``"volume_effect≈-405,544；price_effect≈-5,064,100"``），
    里面每个数字都是**独立**主张。按 constituent 计数后，gate 与
    ``sources.trace_coverage`` / ``runner.acceptance_gate_recheck`` 三端共用同一分母，
    不再出现"gate 说 3 条、覆盖率说 0 条"的口径分裂。``unresolved[]`` 逐 constituent
    落一条，``value`` 放 constituent（float，供复核端 ``_value_grounded`` 直接重判），
    ``evidence_value`` 保留原始复合串作溯源。
    """
    try:
        results = list(tool_results or [])
        by_step = step_value_index(results) if strict else {}
        passed_findings: list[str] = []
        failed_findings: list[dict[str, Any]] = []
        total_claims = 0
        passed_claims = 0
        for idx, f in enumerate(findings or []):
            finding_text = str(getattr(f, "finding", ""))[:120]
            unresolved: list[dict[str, Any]] = []
            total_f = passed_f = 0
            for ev in (getattr(f, "evidence", None) or []):
                claims = numeric_constituents(getattr(ev, "value", None))
                if not claims:
                    continue  # 非数值 evidence（解读/建议）不参与验收
                sql_id = getattr(ev, "sql_id", None)
                if any_tool:
                    resolved = bool(
                        sql_id and resolve_step_source(sql_id, results) is not None
                    )
                else:
                    resolved = bool(
                        sql_id and resolve_sql_source(sql_id, results) is not None
                    )
                for c in claims:
                    total_f += 1
                    # strict：有效 sql_id 之外，还要这个数值真的落在该步骤输出里
                    # （value_match_kind 支持直接/单位换算/同步骤减法三类匹配）
                    match = (value_match_kind(c, str(sql_id or ""), by_step)
                             if strict else "non_strict")
                    if resolved and match is not None:
                        passed_f += 1
                        continue
                    reason = ("value_absent_from_step" if (strict and resolved and match is None)
                              else "no_valid_sql_step")
                    unresolved.append({
                        "sql_id": sql_id or "",
                        "value": c,
                        "evidence_value": getattr(ev, "value", None),
                        "reason": reason,
                        # 有出处但匹配失败时给出诊断（供离线校准）
                        **({"match_attempted": "value_absent_from_step"}
                           if strict and resolved else {}),
                    })
            total_claims += total_f
            passed_claims += passed_f
            item = {
                "index": idx,
                "finding": finding_text,
                "numeric_claims": total_f,
                "traced_claims": passed_f,
                "unresolved": unresolved[:5],
            }
            if total_f == 0 or passed_f == total_f:
                passed_findings.append(finding_text)
            else:
                failed_findings.append(item)
        coverage = (round(passed_claims / total_claims, 4)
                    if total_claims else None)
        return {
            "total": len(findings or []),
            "passed": len(passed_findings),
            "failed": failed_findings,
            "numeric_claims": total_claims,
            "traced_claims": passed_claims,
            "coverage": coverage,
        }
    except Exception as exc:  # fail-open：门禁故障不打断流水线
        logger.warning("验收门禁审计异常（fail-open）：%s", exc)
        return {"error": str(exc), "coverage": None}


def disclosure_note(audit: dict) -> str:
    """根据审计结果生成一条面向 quality_notes 的披露文本；无缺口返回空串。"""
    failed = audit.get("failed") or []
    if not failed:
        return ""
    sample = "；".join(
        f"[{it.get('index')}] {it.get('finding', '')[:40]}"
        for it in failed[:3]
    )
    return (
        f"验收门禁：{len(failed)} 条 finding 的数值证据未通过溯源校验（ACCEPT/01），"
        f"请读者对以下结论保持谨慎：{sample}"
    )


def gate_block_decision(audit: dict,
                        reflect_decision: str | None,
                        false_positive_rate: float | None,
                        fp_threshold: float = 0.1) -> tuple[str, str | None]:
    """GATE-BLOCK/01：按实测误报率决定是否收紧验收门禁到 BLOCK 级。

    逻辑（纯函数）：
    - ``false_positive_rate`` 为 None（gate 没触发过 / 无复核数据）→ **不收紧**，
      保持 Reflection 原决策——没有误报数据就不敢收紧（"不收紧"是有意的保守选择）。
    - ``false_positive_rate`` > ``fp_threshold`` → 误报率太高，收紧会伤害正常用例，
      保持披露（返回原决策 + 一条提醒 note）。
    - ``false_positive_rate`` ≤ ``fp_threshold`` 且 gate 判 failed → 收紧到 REPLAN，
      让 Planner 带着未溯源清单去补查（比 PASS 更严，比 FAIL 宽松——留一轮修复机会）。

    返回 ``(收紧后的决策, 附加 note 或 None)``。
    **从不放松**：传入的决策已是 FAIL 则保持 FAIL。
    """
    # 无误报数据 → 不收紧
    if false_positive_rate is None:
        return reflect_decision or "REPLAN", None
    # 误报率太高 → 保持披露，不收紧
    if false_positive_rate > fp_threshold:
        return reflect_decision or "REPLAN", \
            f"验收门禁误报率 {false_positive_rate:.1%} 超过阈值 {fp_threshold:.0%}，" \
            f"本轮保持披露不收紧（GATE-BLOCK/01）"
    # 误报率低 + gate 判 failed → 收紧到 REPLAN（比 PASS 严、比 FAIL 宽松）
    failed = audit.get("failed") or []
    if failed and reflect_decision == "PASS":
        sample = "；".join(
            f"[{it.get('index')}]" for it in failed[:3]
        )
        return "REPLAN", \
            f"验收门禁收紧：{len(failed)} 条 finding 的数值证据未溯源" \
            f"（误报率 {false_positive_rate:.1%} ≤ {fp_threshold:.0%}，" \
            f"已收紧到 REPLAN）：{sample}"
    return reflect_decision or "REPLAN", None
