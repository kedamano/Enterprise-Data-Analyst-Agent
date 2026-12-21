"""Multi-Agent Supervisor: split complex queries into parallel sub-analyses.

For questions that naturally decompose into independent sub-tasks
(e.g. "compare North vs South China on revenue, AOV, and conversion over
the past 3 months"), the Supervisor:

  1. Plans sub-tasks from ``state.goal`` / ``state.plan`` (LM-free heuristics).
  2. Runs each sub-task through a light pipeline:
       SubContext → SubPlan (schema_search + sql_query) → SubAnalyst → SubReporter
  3. Merges all sub-reports into a single master report.

Sub-tasks never communicate with each other (no cross-contamination).
The Supervisor is only activated when ``_should_supervisor`` returns True;
otherwise the existing single-thread pipeline handles the request.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ....config import get_settings
from ...interfaces import trace_run
from .nodes import run_analyst, run_context, run_executor_all, run_planner, run_reporter
from .state import AgentState, ContextModel, PlanModel, PlanStep
from ....core.multiagent.collaboration import (
    HandoffMachine, DependencyGraphScheduler, RevisionLoop, RevisionResult,
)

logger = logging.getLogger("da.supervisor")

# --------------------------------------------------------------------------- #
# Multi-agent 单例（Phase 5 增量，fail-open）
# --------------------------------------------------------------------------- #
_HANDOFF = HandoffMachine()
_SCHEDULER = DependencyGraphScheduler()
_REVISION = RevisionLoop(revision_budget=3)


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass
class SubTask:
    sub_id: str            # "sub_0", "sub_1", ...
    title: str             # "华北营收分析"
    query: str             # 子任务完整问题（独立描述，不依赖兄弟上下文）
    objective: str         # 分析目标
    metrics: list[str] = field(default_factory=list)
    dimensions: list[str] = field(default_factory=list)
    priority: int = 0      # 并行优先级（0 为最高；同 priority 可并发）
    depends_on: list[str] = field(default_factory=list)  # 依赖的 sub_id
    # 标准交接契约（7 要素，全部带默认值，保持向后兼容）
    identity: str = ""                      # 子任务身份/角色，如「区域营收分析员」
    scope: str = ""                         # 做什么 / 不做什么
    constraints: list[str] = field(default_factory=list)   # 约束，如「只用主源」「只读」「不得跨源 join」
    context: list[str] = field(default_factory=list)       # 携带的父级上下文：父 objective / 时间范围 / 口径
    output_format: dict[str, Any] = field(default_factory=dict)  # 期望产物
    stop_condition: list[str] = field(default_factory=list)       # 停止条件

    def to_contract(self) -> dict[str, Any]:
        """序列化为标准交接契约（7 要素）。"""
        return {
            "identity": self.identity,
            "objective": self.objective,
            "scope": self.scope,
            "constraints": list(self.constraints),
            "context": list(self.context),
            "output_format": dict(self.output_format),
            "stop_condition": list(self.stop_condition),
        }

    def contract_text(self) -> str:
        """把契约渲染成可读文本（交接给子 agent 的说明书）。"""
        of = json.dumps(self.output_format, ensure_ascii=False) if self.output_format else "(未指定)"
        return chr(10).join([
            f"# 子任务契约 {self.sub_id}: {self.title}",
            f"- identity: {self.identity}",
            f"- objective: {self.objective}",
            f"- scope: {self.scope or '(未指定)'}",
            f"- constraints: {'; '.join(self.constraints) if self.constraints else '(无)'}",
            f"- context: {'; '.join(self.context) if self.context else '(无)'}",
            f"- output_format: {of}",
            f"- stop_condition: {'; '.join(self.stop_condition) if self.stop_condition else '(无)'}",
        ])


# --------------------------------------------------------------------------- #
# Heuristic: should we activate the Supervisor?
# --------------------------------------------------------------------------- #
_SPLIT_SIGNALS = (
    "对比", "vs", "以及", "还有", "并且", "和", "与",
    ",", "；", ";",
)

# Common metric keywords used for automatic metric extraction
_METRIC_KEYWORDS = (
    "营收", "收入", "revenue", "客单价", "aov", "arpu",
    "转化率", "conversion", "留存", "retention",
    "毛利", "利润", "profit", "毛利额",
    "订单数", "order", "成交量", "gmv",
    "复购", "复购率", "退货率", "退货",
    "成本", "cost",
)

_DIMENSION_KEYWORDS = (
    "华北", "华南", "华东", "华中", "西北", "西南", "东北",
    "north", "south", "east", "west",
    "区域", "地区", "城市", "渠道", "品类", "产品",
    "月度", "季度", "年度", "日", "week", "month",
)


def _should_supervisor(state: AgentState) -> bool:
    """Heuristic: decide whether to activate the Supervisor.

    Returns True when the plan is complex enough to benefit from splitting.
    Single-metric / single-dimension queries run faster on the normal pipeline.
    """
    settings = get_settings()
    if not getattr(settings, "supervisor_enabled", True):
        return False
    # 用户强制全跑意味着要精细对比，不走 splits
    if getattr(state, "force_full_rerun", False):
        return False
    steps = state.plan.steps if state.plan else []
    dimensions = state.context.dimensions if state.context else []
    metrics = state.context.metrics if state.context else []
    n_steps = len(steps)
    n_cross = len(dimensions) * len(metrics)
    # 单指标 → 不拆（跑 supervisor 反而慢）
    if n_steps < 3 and n_cross < 2:
        return False
    # 核心规则：>= 3 steps 且维度×指标 >= 4
    if n_steps >= 3 and n_cross >= 4:
        return True
    return False


# --------------------------------------------------------------------------- #
# Step 1: plan_subtasks — LM-free heuristic splitting
# --------------------------------------------------------------------------- #
def plan_subtasks(state: AgentState, max_subtasks: int = 4) -> list[SubTask]:
    """Decompose a parent AgentState into independent SubTasks.

    Uses LM-free heuristics (no extra LLM call):
    - Detect split signal words ("对比", "vs", "以及" ...).
    - Match metric and dimension keywords from the query / plan.
    - For simple queries (1 step / single-dimension) return a single-element list.

    Returns at most ``max_subtasks`` sub-tasks.
    """
    ctx = state.context
    dimensions: list[str] = list(ctx.dimensions) if ctx else []
    metrics: list[str] = list(ctx.metrics) if ctx else []

    # Fallback: try to extract from context / plan text
    if not metrics:
        metrics = _extract_metrics_from_query(state.user_query or "")
    if not dimensions:
        dimensions = _extract_dimensions_from_query(state.user_query or "")

    # Simple query → single sub-task (no split benefit)
    n_steps = len(state.plan.steps) if state.plan else 0
    n_cross = len(dimensions) * len(metrics)
    if n_steps < 3 or n_cross < 2:
        return [_make_single_subtask(state, metrics, dimensions)]

    # Complex query: generate Cartesian cross of dimension x metric
    subtasks: list[SubTask] = []
    priority = 0
    for dim in dimensions:
        for met in metrics:
            if len(subtasks) >= max_subtasks:
                break
            _base = _contract_from_state(state)
            sub = SubTask(
                sub_id=f"sub_{len(subtasks)}",
                title=f"{dim}{met}分析",
                query=_build_sub_query(state, dim, met, dimensions, metrics),
                objective=f"分析 {dim} 下的 {met} 表现",
                metrics=[met],
                dimensions=[dim],
                priority=priority,
                depends_on=[],
                identity=f"{dim}{met}分析员",
                scope=f"只分析 {dim} 维度下的 {met} 指标，不跨维度对比，不下全局结论",
                constraints=list(_base["constraints"]),
                context=list(_base["context"]),
                output_format={"report": "markdown", "metrics": ["数值结论"]},
                stop_condition=["拿到 1 条可溯源结论即停"],
            )
            subtasks.append(sub)
        if len(subtasks) >= max_subtasks:
            break

    # If heuristics produced nothing useful, fall back to a single sub-task
    if not subtasks:
        return [_make_single_subtask(state, metrics, dimensions)]

    return subtasks


def _make_single_subtask(
    state: AgentState,
    metrics: list[str],
    dimensions: list[str],
) -> SubTask:
    """Build a single SubTask that wraps the original query unchanged."""
    _base = _contract_from_state(state)
    return SubTask(
        sub_id="sub_0",
        title="综合分析",
        query=state.user_query,
        objective=state.context.objective if state.context else state.user_query,
        metrics=metrics,
        dimensions=dimensions,
        priority=0,
        depends_on=[],
        identity="综合分析员",
        scope="完整回答父级问题，不拆分、不遗漏指标与维度",
        constraints=list(_base["constraints"]),
        context=list(_base["context"]),
        output_format={"report": "markdown", "metrics": ["数值结论"]},
        stop_condition=["拿到可溯源结论即停"],
    )


def _extract_metrics_from_query(query: str) -> list[str]:
    """LM-free metric extraction from user query."""
    found: list[str] = []
    q = query.lower()
    for m in _METRIC_KEYWORDS:
        if m.lower() in q and m not in found:
            found.append(m)
    return found


def _extract_dimensions_from_query(query: str) -> list[str]:
    """LM-free dimension extraction from user query."""
    found: list[str] = []
    q = query.lower()
    for d in _DIMENSION_KEYWORDS:
        if d.lower() in q and d not in found:
            found.append(d)
    return found


def _build_sub_query(
    state: AgentState,
    dim: str,
    met: str,
    all_dims: list[str],
    all_metrics: list[str],
) -> str:
    """Build an independent, self-contained query string for a sub-task."""
    base = state.context.objective if state.context and state.context.objective else state.user_query
    return (
        f"{base}\n\n"
        f"子任务焦点：{dim} 区域下的 {met} 指标分析。\n"
        f"请独立完成该维度×指标的数据查询、分析与结论，不依赖其他子任务的结果。"
    )


def _sub_query_with_contract(state: AgentState, subtask: "SubTask") -> str:
    """子任务 query **带上契约正文**。

    契约若只存 metadata，子 agent 实际看不到 —— 那 7 要素就是死的。
    这里把 identity/scope/constraints/context/output_format/stop_condition
    渲染成前缀，随 query 一起进入子任务提示词。
    """
    lines = [subtask.query, "", subtask.contract_text()]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Step 2: lightweight pipeline for each sub-task
# --------------------------------------------------------------------------- #
def _run_subtask_pipeline(
    parent_state: AgentState,
    subtask: SubTask,
) -> AgentState:
    """Light pipeline for a single sub-task.

    SubContext → SubPlan (schema_search + sql_query) → SubAnalyst → SubReporter
    Does NOT include the heavy Reflection/Reporter chain.
    Reuses existing node functions to avoid logic duplication.
    """
    sub_state = _build_sub_state(parent_state, subtask)
    # Context
    sub_state = run_context(sub_state)
    if sub_state.status in ("ERROR", "CLARIFY"):
        return sub_state
    # Planner (produces plan with schema_search + sql_query steps)
    sub_state = run_planner(sub_state)
    # Executor — run all planned steps
    sub_state = run_executor_all(sub_state)
    # Analyst
    sub_state = run_analyst(sub_state)
    # Reporter (single segment)
    sub_state = run_reporter(sub_state)
    return sub_state


def _build_sub_state(parent_state: AgentState, subtask: SubTask) -> AgentState:
    """Create a fresh AgentState that inherits context but addresses one sub-task."""
    # 契约正文随 query 进入子任务提示词（否则 7 要素只活在 metadata 里，子 agent 看不到）
    _q = _sub_query_with_contract(parent_state, subtask)
    sub_state = AgentState(
        session_id=f"{parent_state.session_id}-{subtask.sub_id}",
        user_query=_q,
        conversation_history=parent_state.conversation_history,
        context=ContextModel(
            objective=subtask.objective,
            metrics=subtask.metrics,
            dimensions=subtask.dimensions,
            analysis_object=parent_state.context.analysis_object if parent_state.context else [],
            time_range=parent_state.context.time_range if parent_state.context else None,
            comparison=parent_state.context.comparison if parent_state.context else None,
            output_format="report",
        ),
        attachment_context=getattr(parent_state, "attachment_context", "") or "",
        mode="full",
        force_full_rerun=False,
        max_replans=getattr(parent_state, "max_replans", 2),
    )
    # Carry metadata
    sub_state.metadata["supervisor_parent_session"] = parent_state.session_id
    sub_state.metadata["supervisor_sub_id"] = subtask.sub_id
    sub_state.metadata["supervisor_sub_title"] = subtask.title
    # Add a minimal plan so that run_planner has at least one step reference
    # The planner will overwrite this, but the state must have a valid PlanModel
    sub_state.plan = PlanModel(
        goal=subtask.objective,
        steps=[
            PlanStep(
                id="sub_ctx",
                objective=f"理解 {subtask.title} 的分析目标",
                action="context",
                tool="context",
            ),
        ],
    )
    return sub_state


# --------------------------------------------------------------------------- #
# Step 3: topological-sort by priority bands, execute in parallel
# --------------------------------------------------------------------------- #
def _topological_bands(subtasks: list[SubTask]) -> list[list[SubTask]]:
    """Group sub-tasks into priority bands.

    Sub-tasks with the same priority that have no unresolved dependencies
    can run in parallel. Each band is a list of sub-tasks to execute concurrently.
    """
    if not subtasks:
        return []
    # Group by priority
    priority_map: dict[int, list[SubTask]] = {}
    for st in subtasks:
        priority_map.setdefault(st.priority, []).append(st)
    # Sort by priority ascending (0 first)
    sorted_priorities = sorted(priority_map.keys())
    bands: list[list[SubTask]] = []
    completed: set[str] = set()
    for prio in sorted_priorities:
        band = [st for st in priority_map[prio]
                if all(d in completed for d in st.depends_on)]
        if band:
            bands.append(band)
            for st in band:
                completed.add(st.sub_id)
    return bands


def _contract_from_state(state: AgentState) -> dict[str, Any]:
    """从父级 AgentState 派生契约要素（确定性，不额外调 LLM）。

    只派生父子任务共享的 constraints / context；objective、identity、scope、
    output_format、stop_condition 由各构造点按子任务语义填写。
    """
    ctx = state.context
    parent_objective = (ctx.objective if ctx and ctx.objective else state.user_query) or ""
    context_list: list[str] = []
    if parent_objective:
        context_list.append(f"父目标: {parent_objective}")
    if ctx:
        tr = ctx.time_range
        if tr and (tr.start or tr.end):
            tr_text = f"{tr.start or '最早'} ~ {tr.end or '最新'}"
            if tr.timezone:
                tr_text += f"（时区 {tr.timezone}）"
            context_list.append(f"时间范围: {tr_text}")
        if ctx.comparison and (ctx.comparison.type or ctx.comparison.period):
            comp = " / ".join(x for x in (ctx.comparison.type, ctx.comparison.period) if x)
            context_list.append(f"口径/对比基准: {comp}")
        if ctx.analysis_object:
            context_list.append(f"分析对象: {', '.join(ctx.analysis_object)}")
    if not context_list:
        context_list.append(f"父查询: {state.user_query or '(空)'}")
    constraints: list[str] = []
    if ctx and ctx.constraints:
        constraints.extend(list(ctx.constraints))
    defaults = ("只读：禁止 DDL/DML", "不得跨源 join：只用子任务自身查询结果", "独立执行：不依赖兄弟子任务结果")
    for d in defaults:
        if d not in constraints:
            constraints.append(d)
    return {"constraints": constraints, "context": context_list}


# --------------------------------------------------------------------------- #
# Step 4a: worker 蒸馏摘要（schema 化输出，防 Supervisor 上下文饱和）
# --------------------------------------------------------------------------- #
@dataclass
class SubTaskSummary:
    """子任务交给 Supervisor 的**蒸馏摘要**（确定性抽取，不发 LLM）。

    只汇总结论层面的信息：关键发现 / 指标 / 局限 / 证据数 / 置信度，
    全量报告由调用方存入 metadata（``full_reports``）而不是塞进 master_report。
    """
    sub_id: str
    title: str
    status: str
    objective: str
    key_findings: list[str] = field(default_factory=list)
    metrics: list[dict[str, Any]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    evidence_count: int = 0
    confidence: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "sub_id": self.sub_id,
            "title": self.title,
            "status": self.status,
            "objective": self.objective,
            "key_findings": list(self.key_findings),
            "metrics": [dict(m) for m in self.metrics],
            "limitations": list(self.limitations),
            "evidence_count": self.evidence_count,
            "confidence": round(float(self.confidence), 4),
        }


def summarize_subtask(state: AgentState, subtask: SubTask) -> SubTaskSummary:
    """确定性抽取子任务蒸馏摘要（不额外调 LLM）。

    数据来源：
    - key_findings: ``state.analysis.findings[].finding``
    - metrics:      ``state.analysis.metrics``
    - limitations:  ``state.analysis.limitations``
    - evidence_count: 各 finding 的 evidence 条数之和
    - confidence:   ``state.reflection.confidence``；无 reflection 时取 findings 置信度均值
    """
    analysis = state.analysis
    findings = list(analysis.findings) if analysis else []
    key_findings = [f.finding for f in findings if f.finding]
    metrics = [dict(m) for m in (analysis.metrics if analysis else [])]
    limitations = list(analysis.limitations) if analysis else []
    evidence_count = sum(len(f.evidence) for f in findings)
    if state.reflection is not None:
        confidence = float(state.reflection.confidence or 0.0)
    else:
        confs = [float(f.confidence or 0.0) for f in findings if f.confidence is not None]
        confidence = sum(confs) / len(confs) if confs else 0.0
    return SubTaskSummary(
        sub_id=subtask.sub_id,
        title=subtask.title,
        status=state.status or "UNKNOWN",
        objective=subtask.objective,
        key_findings=key_findings,
        metrics=metrics,
        limitations=limitations,
        evidence_count=evidence_count,
        confidence=confidence,
    )


def _trim_output(output: Any, max_rows: int) -> Any:
    """截断工具输出里 ``rows`` 的长度，只留前 max_rows 行。

    非 dict / 非 SQL 输出原样返回；``rows`` 为空或超长时截到 max_rows。
    这是 SUPERVISOR-EVIDENCE/01 落盘的防膨胀措施——主 state 用原始 rows
    判溯源，checkpoint 只需要保留能复算报告数字的最小行集。
    """
    if not isinstance(output, dict):
        return output
    trimmed = dict(output)
    rows = trimmed.get("rows")
    if isinstance(rows, list) and len(rows) > max_rows:
        trimmed["rows"] = rows[:max_rows]
        trimmed["_rows_truncated"] = True
        trimmed["_rows_original"] = len(rows)
    return trimmed


def _render_metric(metric: dict[str, Any]) -> str:
    """把 analysis.metrics 里的一个指标 dict 渲染成一行可读文本。"""
    name = metric.get("metric") or metric.get("name") or metric.get("指标") or "(指标)"
    value = metric.get("value")
    if value is None:
        value = metric.get("current") or metric.get("数值")
    extra = []
    for key in ("period", "comparison", "unit", "基准", "note"):
        if key in metric and metric[key] not in (None, ""):
            extra.append(f"{key}={metric[key]}")
    text = f"{name}: {value}"
    if extra:
        text += "（" + "，".join(str(e) for e in extra) + "）"
    return text


# --------------------------------------------------------------------------- #
# Step 4: merge all sub-reports into a master report
# --------------------------------------------------------------------------- #
def _merge_reports(
    subtask_results: dict[str, AgentState],
    subtasks: list[SubTask],
    bands: list[list[SubTask]],
    total_wall_ms: float,
) -> tuple[str, dict[str, Any]]:
    """把各子任务**蒸馏摘要**合并成 master_report（防 Supervisor 瓶颈）。

    worker 返回的**全量报告**不进 master_report，只写入
    ``supervisor_meta["full_reports"]``（metadata 兜底存取）。
    失败子任务以错误占位呈现，不影响其它子任务与主报告的产出。
    """
    sections: list[str] = []
    sections.append("# 综合分析报告（Supervisor 并行子任务 · 蒸馏摘要）")
    full_reports: dict[str, dict[str, Any]] = {}
    for subtask in subtasks:
        sub_state = subtask_results.get(subtask.sub_id)
        full_reports[subtask.sub_id] = {
            "title": subtask.title,
            "status": sub_state.status if sub_state else "NOT_EXECUTED",
            "error": sub_state.error if sub_state else None,
            "full_report": (sub_state.report or "") if sub_state else "",
            "contract": subtask.to_contract(),
            # SUPERVISOR-EVIDENCE/01：子 state 的 findings 与工具结果是子报告
            # 正文里所有数字的**唯一出处**。早期只存 ``full_report``，导致主
            # state 的 ``tool_results`` 为空、eval 把子报告里真查出来的
            # ``6,937`` / ``2,585,238.81`` 等判为幻觉（r_anomaly 实测）。
            # 有界：子 state 最多存 200 条工具结果；每条 output 里的 rows 截到
            # 500 行——避免 checkpoint 因某个子任务返回 10 万行而膨胀到 GB 级。
            "findings": [
                {"finding": str(getattr(f, "finding", "")),
                 "confidence": float(getattr(f, "confidence", 0.0) or 0.0),
                 "evidence": [
                     {"sql_id": str(getattr(e, "sql_id", "")),
                      "value": getattr(e, "value", None),
                      "note": str(getattr(e, "note", "") or "")}
                     for e in (getattr(f, "evidence", None) or [])
                 ]}
                for f in (getattr(getattr(sub_state, "analysis", None), "findings", None) or [])
            ] if sub_state is not None else [],
            "tool_results": [
                {
                    "step_id": str(getattr(tr, "step_id", "")),
                    "tool": str(getattr(tr, "tool", "")),
                    "status": str(getattr(tr, "status", "")),
                    "output": _trim_output(getattr(tr, "output", None), 500),
                }
                for tr in ((getattr(sub_state, "tool_results", None) or [])[:200])
            ] if sub_state is not None else [],
        }
        if sub_state is None:
            sections.append(f"## {subtask.title}: [子任务 {subtask.sub_id} 未执行]")
            continue
        if sub_state.status in ("ERROR", "FAILED"):
            err = sub_state.error or sub_state.status
            sections.append(
                chr(10).join([
                    f"## {subtask.title}: [子任务 {subtask.sub_id} 失败]",
                    f"> 错误信息: {err}",
                ])
            )
            continue
        summary = summarize_subtask(sub_state, subtask)
        lines = [f"## {subtask.title}（{subtask.sub_id}）:"]
        if summary.key_findings:
            lines.append("**关键发现**")
            lines.extend(f"- {f}" for f in summary.key_findings)
        if summary.metrics:
            lines.append("**指标**")
            lines.extend(f"- {_render_metric(m)}" for m in summary.metrics)
        if summary.limitations:
            lines.append("**局限**")
            lines.extend(f"- {lim}" for lim in summary.limitations)
        lines.append(f"> 置信度 {summary.confidence:.2f} · 证据 {summary.evidence_count} 条")
        sections.append(chr(10).join(lines))

    sep = chr(10) + "---" + chr(10)
    master_report = sep.join(sec.rstrip(chr(10)) for sec in sections)
    supervisor_meta: dict[str, Any] = {
        "total_subtasks": len(subtasks),
        "parallel_bands": len(bands),
        "total_wall_time_ms": int(total_wall_ms),
        "subtask_ids": [st.sub_id for st in subtasks],
        "full_reports": full_reports,
    }
    return master_report, supervisor_meta


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #
def run_supervisor(
    parent_state: AgentState,
    traces_dir: Path | None = None,
) -> AgentState:
    """Supervisor entry point.

    1. Plan sub-tasks from parent_state.
    2. If only 1 sub-task → return parent_state unchanged (fall back to main pipeline).
    3. Topological-sort sub-tasks into priority bands.
    4. Within each band, execute sub-tasks in parallel via ThreadPoolExecutor.
    5. Merge all sub-reports into a single master_report on parent_state.
    """
    settings = get_settings()
    max_subtasks = int(getattr(settings, "max_subtasks", 4))
    max_workers = int(getattr(settings, "supervisor_max_parallel", 4))
    timeout_per = float(getattr(settings, "supervisor_timeout_per_subtask_s", 120.0))

    subtasks = plan_subtasks(parent_state, max_subtasks=max_subtasks)

    # Fallback: single sub-task → let the main pipeline handle it
    if len(subtasks) <= 1:
        logger.info("Supervisor: 仅 %d 个子任务，跳过并行，回退主流水线", len(subtasks))
        return parent_state

    logger.info(
        "Supervisor 启动: %d 个子任务, max_workers=%d",
        len(subtasks), max_workers,
    )

    # --- Phase 5 增量：Handoff 原子路由更新（fail-open）---
    try:
        _HANDOFF.handoff(
            session_id=parent_state.session_id,
            target_member="supervisor",
            context={
                "subtask_count": len(subtasks),
                "subtask_ids": [st.sub_id for st in subtasks],
            },
        )
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.debug("Handoff 原子路由更新异常（忽略）: %s", exc)

    wall_start = time.monotonic()
    subtask_results: dict[str, AgentState] = {}
    errors: dict[str, str] = {}
    bands = _topological_bands(subtasks)

    # --- Phase 5 增量：DependencyGraph 原子调度（fail-open）---
    from ....core.multiagent.collaboration import TaskNode as _MTTaskNode
    for st in subtasks:
        try:
            _SCHEDULER.add_task(_MTTaskNode(
                task_id=st.sub_id, title=st.title,
                dependencies=list(st.depends_on),
            ))
        except Exception:
            pass  # 依赖图注册失败不阻断主流程（fail-open）

    with trace_run(
        run_id=f"{parent_state.session_id}-supervisor",
        trace_dir=traces_dir,
    ):
        for band_idx, band in enumerate(bands):
            if len(band) == 1:
                # Single task in this band — run inline (no thread overhead)
                st = band[0]
                try:
                    subtask_results[st.sub_id] = _run_subtask_pipeline(parent_state, st)
                except Exception as exc:
                    logger.warning("子任务 %s 异常: %s", st.sub_id, exc)
                    err_state = _error_sub_state(parent_state, st, str(exc))
                    subtask_results[st.sub_id] = err_state
                    errors[st.sub_id] = str(exc)
            else:
                # Parallel execution
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    future_map = {
                        pool.submit(_run_subtask_pipeline, parent_state, st): st
                        for st in band
                    }
                    for future in as_completed(future_map, timeout=timeout_per * len(band)):
                        st = future_map[future]
                        try:
                            subtask_results[st.sub_id] = future.result(timeout=timeout_per)
                        except Exception as exc:
                            logger.warning("子任务 %s 异常: %s", st.sub_id, exc)
                            err_state = _error_sub_state(parent_state, st, str(exc))
                            subtask_results[st.sub_id] = err_state
                            errors[st.sub_id] = str(exc)

    wall_ms = (time.monotonic() - wall_start) * 1000.0

    # Merge
    master_report, supervisor_meta = _merge_reports(subtask_results, subtasks, bands, wall_ms)

    # --- Phase 5 增量：RevisionLoop 检查与修订循环（fail-open）---
    try:
        class _Maker:
            def run(self, task):
                return type("C", (), {"version": 0, "value": master_report})()
            def revise(self, c, f):
                return type("C", (), {"version": c.version + 1,
                                      "value": c.value + "\n\n" + f})()
        class _Reviewer:
            def inspect(self, c, req):
                return type("E", (), {"meets_requirements": bool(c.value)})()
            def explain(self, v, e):
                return "报告需补充关键指标与口径说明"
        _rev = _REVISION.run(None, _Maker(), _Reviewer())
        if _rev.final_decision == "passed":
            master_report = _rev.candidate.value
        else:
            # 达标退出未达成：保留证据，仍交付（fail-open，不阻断）
            supervisor_meta["revision_incomplete"] = True
            master_report = _rev.candidate.value if _rev.candidate else master_report
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.debug("RevisionLoop 修订循环异常（忽略）: %s", exc)

    # Write results into parent_state
    parent_state.report = master_report
    parent_state.status = "FINISH"
    parent_state.metadata["supervisor"] = supervisor_meta
    if errors:
        parent_state.metadata["supervisor"]["errors"] = errors

    logger.info(
        "Supervisor 完成: %d 个子任务, %d 个并行波段, %.1fms",
        len(subtasks), len(bands), wall_ms,
    )
    return parent_state


def _error_sub_state(
    parent_state: AgentState,
    subtask: SubTask,
    error_msg: str,
) -> AgentState:
    """Build an error-state AgentState for a failed sub-task."""
    state = _build_sub_state(parent_state, subtask)
    state.status = "ERROR"
    state.error = error_msg
    state.report = f"子任务 {subtask.sub_id} ({subtask.title}) 执行失败: {error_msg}"
    return state
