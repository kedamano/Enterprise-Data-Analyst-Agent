"""D42：**prompt 预算强制执行**。

Gap 原文（`docs/对标企业级Gap.md` 三）：
> `budget.truncate` 只用于 `long_hits` 文本截断（500 字符）；
> **system/工具/历史整体预算仍未分配**。

核实：`fit_to_budget` / `estimate_tokens` 在 `app/` 下**零调用**（只在测试里用过）
——"实现了但从未接进真实链路"。

风险很具体：`build_user_message` 直接 `json.dumps(task_context)`，而 analyst 的
payload 带 `tool_results[].output.rows`。8 个工具结果轻易把单次 prompt 推到十几万字符。

三条设计约束
------------
1. **不许静默**：压缩必须留说明，并且**写进给模型看的那份文本**——只在日志里等于没留；
2. **围栏必须仍然合法**：直接砍序列化后的字符串会把 `<task_context>` 砍坏，
   所以压缩发生在**序列化之前**（按 key 结构化地砍）；
3. **优先级**：`context` / `plan` 是回答所必需 → 最后才动；
   `tool_results` 的行数据最占地方 → 先砍。
"""
from __future__ import annotations

import copy
import json
from typing import Any, Callable, Optional

from ..memory.budget import estimate_tokens

# 压缩顺序：先动"行数据"，再动整个工具结果，最后才是高优先级字段
_ROW_HOLDERS = ("rows", "row_sample", "sample_rows")
# 绝不压缩的顶层键（回答所必需）。
#
# ⚠️ 这里的键名**不是**所有阶段都有的：analyst 的 payload 带 ``context``/``plan``，
# 但 **planner / context 阶段没有这两个键**（它们的 task_context 是摊平的
# ContextModel + 附加字段）。原实现写死 ``("context", "plan")``，
# 于是 planner 一旦超预算，兜底分支会把**整个 task_context 清空**——
# 连 ``objective`` 和 ``discovered_schema`` 一起丢掉，planner 直接瞎编。
# 现在兜底改成"保留**所有**已存在的键"（只丢真正超额的键），
# 并对"一个都不留"的情况做显式标记（不许静默）。
_NEVER_DROP = ("context", "plan")

# 兜底保留：这些键在任何阶段都代表"回答所必需的事实"，不能被兜底分支丢掉。
_KEEP_ON_FALLBACK = (
    "objective", "analysis_object", "metrics", "dimensions", "filters",
    "time_range", "comparison", "output_format", "constraints", "assumptions",
    "clarification_required", "clarification_questions",
    "discovered_schema", "sql_dialect", "semantic_constraints", "business_semantics",
    "available_tools", "external_tools", "uploaded_datasets", "uploaded_images",
    "data_source_priority", "previous_attempt", "known_pitfalls",
    "active_skills", "active_skill_ids", "disclosed_capabilities",
    "user_query", "mode",
)


def _size(obj: Any) -> int:
    return estimate_tokens(json.dumps(obj, ensure_ascii=False, default=str))


def _shrink_rows(ctx: dict, notes: list[str]) -> bool:
    """把**最旧**的工具结果先减半，逐步逼近（避免一次砍太狠）。

    ⚠️ **只有真的变短才返回 True**。此前写成 ``keep = max(1, len//2)``：
    当 ``len(rows) == 1`` 时 ``keep == 1``，长度不变却仍返回 True →
    调用方的 ``while`` **死循环**（测试当场挂满 180s 超时才暴露）。
    "返回真表示有进展"这种约定，必须在**每个**分支上成立。
    """
    results = ctx.get("tool_results")
    if not isinstance(results, list):
        return False
    for tool in results:                      # 从旧到新
        out = tool.get("output") if isinstance(tool, dict) else None
        if not isinstance(out, dict):
            continue
        for key in _ROW_HOLDERS:
            rows = out.get(key)
            if isinstance(rows, list) and len(rows) > 1:
                keep = max(1, len(rows) // 2)
                out[key] = rows[:keep]
                notes.append(f"压缩 {tool.get('step_id', '?')}.output.{key}："
                             f"{len(rows)} → {keep} 行")
                return True
    return False


def _drop_oldest_tool_result(ctx: dict, notes: list[str]) -> bool:
    results = ctx.get("tool_results")
    if isinstance(results, list) and len(results) > 1:
        dropped = results.pop(0)              # 留最新的一条（最相关）
        notes.append(f"丢弃工具结果 {dropped.get('step_id', '?')}（预算不足，保留更新的）")
        return True
    return False


def enforce_context_budget(
        context: dict, budget_tokens: int,
        estimate: Optional[Callable[[Any], int]] = None) -> tuple[dict, list[str]]:
    """把 ``task_context`` 压进 token 预算 → ``(压缩后, 说明清单)``。

    ``budget_tokens <= 0`` → **不压缩**（向后兼容：既有调用点不传就不变行为）。

    策略**分阶段、可解释**（每次只动一处，便于定位"为什么模型没看到数据"）：
    ① 行数据减半（最旧的先）→ ② 丢弃最旧的整条工具结果
    → ③ 最后兜底：只留 ``context``/``plan`` 并标注。
    每一步都写进 ``notes``（**不许静默**）。
    """
    if not budget_tokens or budget_tokens <= 0:
        return context, []
    estimate = estimate or _size
    out = copy.deepcopy(context)
    notes: list[str] = []
    if estimate(out) <= budget_tokens:
        return out, notes

    # ①②：先砍工具结果，直到进预算或无可再砍
    while estimate(out) > budget_tokens:
        if _shrink_rows(out, notes) or _drop_oldest_tool_result(out, notes):
            continue
        break

    # ③：兜底——保留"回答所必需"的字段。
    #
    # ⚠️ 断在哪（真实缺陷）：原实现写死 ``kept = {k: out[k] for k in ("context","plan")}``。
    # 但 **planner / context 阶段的 task_context 没有这两个键**（它们是摊平的
    # ContextModel + 附加字段），于是超预算时 ``kept`` 变成空 dict ——
    # 整个 task_context 被清空，连 ``objective`` / ``discovered_schema`` 一起丢，
    # planner 直接瞎编表名。实测复现：``enforce_context_budget(planner_ctx, 1)``
    # 返回 ``{}``。
    #
    # 修法：兜底保留"该阶段**实际存在**的必需字段"——优先 ``context``/``plan``
    # （analyst 形状），否则用**跨阶段通用**的必需键清单（planner/context 形状）。
    # 仍然**不删键**（键名本身是给模型的能力信号），只是不再无差别清空。
    if estimate(out) > budget_tokens:
        keep_keys = [k for k in _NEVER_DROP if k in out]
        if not keep_keys:
            # planner / context 形状：按跨阶段必需键保留
            keep_keys = [k for k in _KEEP_ON_FALLBACK if k in out]
        kept = {k: out[k] for k in keep_keys}
        dropped_keys = sorted(set(out) - set(kept))
        if dropped_keys and estimate(kept) < estimate(out):
            notes.append("预算仍不足，已丢弃字段：" + "、".join(dropped_keys))
            out = kept
        if not out:
            # 连必需字段都不在（payload 形状完全陌生）→ 如实说明，**绝不静默**
            notes.append(
                "预算仍不足且未识别出可保留的必需字段，"
                "task_context 已降级为空（模型将缺少全部结构化上下文）"
            )

    if estimate(out) > budget_tokens:
        # **如实说明**：压不到预算内就不假装压到了（与"降级要可见"同一条纪律）
        notes.append(f"预算未完全满足：当前约 {estimate(out)} tokens > {budget_tokens}")
    return out, notes
