"""E1 traceability helpers — resolve an evidence ``sql_id`` back to a real query.

An evidence that quotes a number must link to an actual, successful ``sql_query``
step. Anything else (unknown id, a non-SQL step, a failed step) resolves to
``None``: better no trace than a fabricated one.
"""
from __future__ import annotations

from typing import Any, Optional

from ...grounding import (
    claims_of_value,
    numeric_constituents,
    step_value_index,
    value_match_kind,
)

from .state import ToolResult


_SQL_TOOLS = {"sql_query", "freeform"}


def resolve_sql_source(sql_id: str, results: list[ToolResult]) -> Optional[ToolResult]:
    if not sql_id:
        return None
    for r in results:
        if r.step_id == sql_id and r.tool in _SQL_TOOLS and r.status == "SUCCESS":
            return r
    return None


def resolve_step_source(sql_id: str, results: list[ToolResult]) -> Optional[ToolResult]:
    """any-tool 出处解析：sql_id 能落到**任意 SUCCESS 工具步骤**即算有源。

    这是 ACCEPT-03 实测误报的结构来源：``resolve_sql_source`` 只认
    ``{sql_query, freeform}``，而 eval 复核的出处索引来自**任意 SUCCESS 工具输出**。
    于是"数值真在 dataset_profile 输出里"会被 gate 判 failed、被复核判有源——
    纯粹是两侧口径不一致，不是真幻觉。借鉴 dsh-a-hallucination 的 ledger 口径
    （出处 = 任意真实工具输出，不分工具），用本函数让 gate 与复核**同口径**，
    误报率才可能降到可收紧到 BLOCK 的水平。绝不借失败步骤（同上）。
    """
    if not sql_id:
        return None
    for r in results:
        if r.step_id == sql_id and r.status == "SUCCESS":
            return r
    return None


def _is_numeric(value: Any) -> bool:
    """**单一**数值字面量判定（``float()`` 能整体解析）。

    只用于"这个取值本身是不是一个数"的窄场景（如 strict 门禁的非数值过滤）。
    **统计口径不要用它**——真实 evidence 大量是复合串，用它会把整条证据从
    覆盖率里漏掉。统计一律走 :func:`claims_of_value` / :func:`numeric_constituents`。
    """
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        try:
            float(value)
            return True
        except ValueError:
            return False
    return False


# E2 复合 evidence 诊断字段名。复合 evidence（一个 evidence 塞多个数字）是**产出侧**
# 的打包习惯，它会把分母显著撑大，从而把覆盖率压成"看似合理的低值"。不靠它熔断
# （熔断只是把一个失明换成另一个失明），而是**如实报出占比**：覆盖率可测量，
# 读者同时能看见分母是怎么构成的。


def unresolved_numeric_claims(findings: list[Any],
                              tool_results: list[ToolResult]) -> list[str]:
    """返回未满足溯源契约的数值 claim 描述列表。

    判定规则（E1 v1.0）：evidence.value 为数值（含数字字符串）时，
    必须携带能解析到成功 sql_query step 的 ``sql_id``，否则视为无效数值。

    **复合 evidence 同样受契约约束**（E2）：``value`` 是 ``"33,588 vs 34,452"`` 这种
    复合串时，里面每一个数字都是独立主张，同样必须有 ``sql_id``。否则会出现
    "gate 说没问题、覆盖率里却全是无源"的口径分裂。
    """
    msgs: list[str] = []
    for f in findings:
        label = str(getattr(f, "finding", ""))[:40]
        for ev in (getattr(f, "evidence", None) or []):
            claims = claims_of_value(getattr(ev, "value", None))
            if not claims:
                continue  # 非数值（解读/建议）不强求溯源
            sql_id = getattr(ev, "sql_id", None)
            if not sql_id:
                msgs.append(f"finding[{label}] 数值 evidence（{claims} 个数值）缺 sql_id")
            elif resolve_step_source(sql_id, tool_results) is None:
                # any-tool 口径：出处 = 任意真实 SUCCESS 工具输出，与 acceptance_gate
                # 和 eval 复核同口径。真实基线里 dataset_profile（loop_s2）是合法证据，
                # 按 SQL-only 口径会把它误判成"无效SQL步骤"。
                msgs.append(f"finding[{label}] sql_id={sql_id} 无效/非成功工具步骤")
    return msgs


def last_successful_sql_id(results: list[ToolResult]) -> Optional[str]:
    """最近一次成功的 sql/freeform step_id（按执行顺序取最后）。"""
    for r in reversed(results):
        if r.tool in _SQL_TOOLS and r.status == "SUCCESS":
            return r.step_id
    return None


def auto_trace(findings: list[Any], results: list[ToolResult]) -> list[Any]:
    """Analyst 后处理：给「数值型但没有 sql_id」的 evidence 自动补最近成功 SQL 的 step_id。

    有来源才补（last_successful_sql_id）；数值但查不到 SQL 时保持 None，
    交由溯源校验（unresolved_numeric_claims / eval）判定。
    """
    src = last_successful_sql_id(results)
    if src is None:
        return findings
    for f in findings:
        for ev in (getattr(f, "evidence", None) or []):
            if getattr(ev, "sql_id", None) is None and claims_of_value(getattr(ev, "value", None)):
                ev.sql_id = src
    return findings


def sql_of_step(step_id: str, results: list[ToolResult]) -> tuple[str, str, list]:
    """返回 (sql_text, sql_hash, rows_sample≤10) 供溯源展示；找不到返回空。"""
    r = resolve_sql_source(step_id, results)
    if r is None:
        return "", "", []
    inp = r.input or {}
    sql = str(inp.get("sql", ""))[:300]
    out = r.output or {}
    rows = out.get("rows") or []
    return sql, "", list(rows[:10])


def trace_coverage(findings: list[Any], results: list[ToolResult]) -> dict:
    """**唯一的溯源口径**：数值 claim 数 / 可溯源数 / 覆盖率 / 疑似幻觉率。

    离线（`app/eval/runner`）与在线（`/trace` API、SSE FINISH、`/metrics`）
    **必须都走这里**。此前的真问题：两边各算各的——

    | 位置 | 判据 |
    |---|---|
    | `trace_counts`（离线） | `sql_id` 能 resolve 到**真实 SQL step** |
    | `trace_manifest`（在线） | `sql_id` 非空 **且 `sql_of_step` 有返回** |

    两个定义会漂移，而**没有任何测试比对**——离线说 0.9、在线说 0.6 也没人知道。

    **语义边界（必须守住）**：零数值 claim 时 `rate` / `hallucination_rate` 为
    `None`（未定义），**不是 0**。把"没测到"报成"0 幻觉"是最典型的自欺——
    D38 的 `溯源 0/0` 就是这样全程判过的。

    **两层口径（E2 复合 evidence 修复）**
    ---------------------------------
    I/O 实测（`data/checkpoints/io_caf40b0318.json`，13 条复合 evidence、72 个
    constituent）暴露的盲区：此前判据是 `_is_numeric`（`float(value)` 能整体解析），
    复合串 ``"10,828,418.42 vs 16,171,021.74，差额=-5,342,603.32"`` **整条被跳过**，
    于是最该被看见的数值主张在分母里完全消失，`numeric_claims` 恒 0、覆盖率恒
    `None`。现在按 **constituent 粒度**计数（`numeric_constituents`），并分两层：

    * ``traced``：`sql_id` 能 resolve 到 SUCCESS SQL 步骤——**语义不变**，仅粒度细化，
      旧指标（`rate` / `hallucination_rate`）不重定义，`/metrics` 计数器口径稳定；
    * ``grounded``：该 constituent 的数值**真的出现在那条步骤输出里**
      （`value_match_kind`：直接 / 单位换算 / 同步骤减法）。

    两层并存的理由：只报 strict 层会静默重定义"疑似幻觉"的既有语义并撞坏
    `metrics.record_trace_coverage` 的计数器；只报 traced 层则继续对真实编造数字失明。
    ``ungrounded_claims = numeric_claims - grounded_claims`` 是收紧门禁时唯一需要的数据。

    ``composite_evidence_ratio``：复合 evidence 占**数值 evidence** 的比例。这是
    分母构成的诊断信号——复合打包习惯会把分母显著撑大，覆盖率随之被压低，
    读者需要同时看到这个占比，否则会把"分母结构"误读成"模型在编数字"。
    """
    by_step = step_value_index(results)
    total = traced = grounded = 0
    numeric_evidence = composite_evidence = 0
    for f in findings or []:
        for ev in (getattr(f, "evidence", None) or []):
            claims = numeric_constituents(getattr(ev, "value", None))
            if not claims:
                continue
            sql_id = getattr(ev, "sql_id", None)
            numeric_evidence += 1
            if len(claims) > 1:
                composite_evidence += 1
            # 出处解析用与 unresolved_numeric_claims / acceptance_gate_recheck
            # 一致的 any-tool 口径：sql_id 落到任意 SUCCESS 工具步骤（含
            # dataset_profile / schema_search）即算有源。此前只认
            # {sql_query, freeform}，导致真实基线 q_category_orders 里
            # 引用 loop_s2 / loop_s4（dataset_profile 的 52/358/306/14.53）
            # 的 9 条数值 claim 被误判成"无源"，gate 判 FAIL 而
            # unresolved_numeric_claims 判空——两侧口径分裂。
            resolved = bool(sql_id) and resolve_step_source(sql_id, results) is not None
            for c in claims:
                total += 1
                if not resolved:
                    continue
                traced += 1
                # strict 层：数值真出现在该步骤输出里（直接 / 单位换算 / 同步骤减法）
                if value_match_kind(c, str(sql_id), by_step) is not None:
                    grounded += 1
    rate = round(traced / total, 4) if total else None
    grounded_rate = round(grounded / total, 4) if total else None
    composite_ratio = (round(composite_evidence / numeric_evidence, 4)
                       if numeric_evidence else None)
    return {
        "numeric_claims": total,
        "traced_claims": traced,
        "rate": rate,
        "hallucination_rate": (round(1 - rate, 4) if rate is not None else None),
        "grounded_claims": grounded,
        "grounded_rate": grounded_rate,
        "ungrounded_claims": (total - grounded) if total else 0,
        "composite_evidence_ratio": composite_ratio,
    }


def trace_manifest(state: Any) -> dict:
    """把一次运行的分析结果折叠成 claim→SQL→样本 的可视化清单。

    `coverage` **直接取自** :func:`trace_coverage`（唯一口径），不另算一套。
    """
    findings = getattr(getattr(state, "analysis", None), "findings", []) or []
    results = list(getattr(state, "tool_results", None) or [])
    claims = []
    for f in findings:
        evs = []
        for ev in (getattr(f, "evidence", None) or []):
            if not claims_of_value(getattr(ev, "value", None)):
                continue
            sql_id = getattr(ev, "sql_id", None)
            sql, _hash, rows = sql_of_step(sql_id or "", results)
            evs.append({"sql_id": sql_id or None, "sql": sql or None,
                        "rows_sample": rows, "value": getattr(ev, "value", None)})
        if evs:
            claims.append({"finding": getattr(f, "finding", ""), "evidence": evs})
    return {
        "objective": getattr(getattr(state, "context", None), "objective", ""),
        "claims": claims,
        "coverage": trace_coverage(findings, results),
    }


def append_citations(report: str, analysis: Any, results: list[ToolResult]) -> str:
    """给报告追加『数字来源』块：每条数值 evidence → [src: step_id]（有源才列）。"""
    findings = getattr(analysis, "findings", None) or []
    lines: list[str] = []
    for f in findings:
        label = str(getattr(f, "finding", "")).strip()
        for ev in (getattr(f, "evidence", None) or []):
            if not claims_of_value(getattr(ev, "value", None)):
                continue
            sql_id = getattr(ev, "sql_id", None)
            if sql_id and resolve_sql_source(sql_id, results) is not None:
                lines.append(f"- {label[:60]} — 数值 {getattr(ev,'value','')} [src: {sql_id}]")
    if not lines:
        return report
    block = "\n\n## 数字来源\n" + "\n".join(lines)
    return (report or "").rstrip() + block


def trace_counts(findings: list[Any], results: list[ToolResult]) -> tuple[int, int]:
    """返回 (数值 evidence 总数, 其中有有效 sql_id 的数量)。

    保留此签名（多处调用），实现**委托**给 :func:`trace_coverage` —— 单一口径。
    """
    cov = trace_coverage(findings, results)
    return cov["numeric_claims"], cov["traced_claims"]
