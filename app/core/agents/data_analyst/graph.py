"""Analysis orchestration driver.

``run_analysis`` is a framework-agnostic state-machine that walks the spec's
pipeline:

    Context → Planner → [Executor*] → Analyst → Reflection
                                    └─ REPLAN ─→ Planner
                       Reflection → PASS → Reporter → FINISH

It is the single entry point used by the API layer. A streaming variant
(``stream_analysis``) yields a snapshot after every node for progressive UIs.
An optional LangGraph ``build_graph`` is provided for teams that want the graph
visualised / deployed on a LangGraph server (requires ``langgraph``).
"""
from __future__ import annotations

import contextvars
import logging
import time
import uuid
from typing import AsyncGenerator, Iterator, Callable

from ....config import get_settings
from ....infrastructure.budget import BudgetManager, get_budget_manager
from ...interfaces import trace_run  # A: 经 core.interfaces 中转，解耦 infrastructure.observability
from .checkpoint import load as checkpoint_load, save as checkpoint_save
from .state import AgentState

from .nodes import (
    iter_executor_all,
    run_analyst,
    run_context,
    run_executor,
    run_executor_all,
    run_planner,
    run_reflection,
    run_reporter,
)
from .self_consistency import sample_analyst
from .modes import is_conversation_query, terminal_conversation

logger = logging.getLogger("da.graph")


def _wall_deadline_exceeded(start: float | None) -> str | None:
    """PIPELINE-WALL/01：整条流水线的**墙钟总时长熔断**判定。

    ``llm_hard_deadline_s`` 只管单次 LLM 调用；真实卡死是"慢模型多轮 replan"——
    每轮都在单次超时内、但轮数 × 单轮叠加可到 26+ 分钟而无人叫停。本判定在每轮
    循环开始检查已耗时，超限即让驱动循环带 best-effort 报告提前收尾。
    返回超时消息（供 ``state.error``），未超时返回 ``None``。deadline=0 关闭。
    """
    if start is None:
        return None
    try:
        deadline = float(get_settings().pipeline_wall_deadline_s or 0)
    except Exception:
        deadline = 0.0
    if deadline <= 0:
        return None
    elapsed = time.monotonic() - start
    if elapsed < deadline:
        return None
    return (
        f"PIPELINE_WALL: 流水线总时长 {elapsed:.0f}s 超过上限 {deadline:.0f}s，"
        f"提前收尾（多轮 replan 或慢模型叠加，非单次调用超时）"
    )

# Replay / test hook: stack of replaced tool implementations so nested overrides
# restore correctly. Each entry is {tool_name: replacement_fn}.
# SEC/03: 改用 ContextVar 实现请求级隔离，防止并发请求互相污染。
_TOOL_OVERRIDE_STACK: contextvars.ContextVar[list[dict[str, Callable]]] = contextvars.ContextVar(
    "da_tool_override_stack", default=[]
)


def _get_tool_override_stack() -> list[dict[str, Callable]]:
    """获取当前请求的覆盖栈。"""
    return _TOOL_OVERRIDE_STACK.get()


def _apply_tool_overrides(overrides: dict[str, Callable]) -> None:
    """测试/Replay 用：替换 REGISTRY 中的 tool 实现。

    调用一次 ``_clear_tool_overrides()`` 恢复。支持嵌套：多次 apply 时 LIFO
    恢复，内层退出只恢复内层覆盖的工具。
    """
    from ....core.tools import REGISTRY
    stack = _get_tool_override_stack()
    # 记录每个工具被覆盖前的原实现（None = 原本不存在），
    # 否则 _clear_tool_overrides 只能 pop 删除，把原本存在的工具从 REGISTRY 抹掉，
    # 下游所有依赖该工具的调用（如 sql_query）会失败——这是实测踩到的真回归。
    original = {name: REGISTRY.get(name) for name in overrides}
    stack.append({"overrides": dict(overrides), "original": original})
    for name, fn in overrides.items():
        REGISTRY[name] = fn


def _clear_tool_overrides() -> None:
    """``_apply_tool_overrides`` 的对称操作：撤销最近一次覆盖。"""
    from ....core.tools import REGISTRY
    stack = _get_tool_override_stack()
    if stack:
        frame = stack.pop()
        for name, fn in frame["original"].items():
            if fn is None:
                REGISTRY.pop(name, None)   # 原本不存在 → 删除
            else:
                REGISTRY[name] = fn        # 原本存在 → 还原原实现



def _check_budget(state: AgentState, estimated: int = 5000) -> None:
    """三级预算检查，结果写入 ``state.metadata["budget"]``。

    异常路径全部 try/except → fail-open，预算模块任何故障都不打断分析主路径。
    若 budget_enabled=false 或 manager 不可用，直接跳过。
    """
    settings = get_settings()
    if not settings.budget_enabled:
        return
    try:
        manager = get_budget_manager(settings)
        user_id = ""
        tenant_id = ""
        try:
            from ....core.security.auth import current_principal
            principal = current_principal()
            user_id = getattr(principal, "user_id", "") or ""
            tenant_id = getattr(principal, "tenant", "") or ""
        except Exception:
            pass

        session_dec = manager.check_session(state.session_id, estimated)
        user_dec = manager.check_user_daily(user_id, estimated)
        tenant_dec = manager.check_tenant_monthly(tenant_id, estimated)

        if session_dec.level == "EXCEEDED" and session_dec.suggested_model:
            state.metadata["budget_degraded_to"] = session_dec.suggested_model
        elif session_dec.level == "EXCEEDED" and settings.budget_overrun_policy == "deny":
            from ....infrastructure.budget import BudgetExceededError
            raise BudgetExceededError(f"session budget exceeded: {session_dec.current}/{session_dec.limit}")

        state.metadata["budget"] = {
            "session": {"ratio": session_dec.ratio, "level": session_dec.level},
            "user_daily": {"ratio": user_dec.ratio, "level": user_dec.level},
            "tenant_monthly": {"ratio": tenant_dec.ratio, "level": tenant_dec.level},
        }
    except BudgetExceededError:
        raise
    except Exception:
        logger.warning("预算检查异常（已 fail-open，忽略）", exc_info=True)


def _new_state(session_id: str, user_query: str, history: list | None = None,
               force_full_rerun: bool = False,
               skill_ids: list[str] | None = None,
               expert_ids: list[str] | None = None,
               plan_override: dict | None = None) -> AgentState:
    from ....core.attachments import get_attachment_store
    _sid = session_id or ""
    try:
        attach_ctx = get_attachment_store().describe(_sid)
    except Exception:
        attach_ctx = ""
    # ATTACH/01：把附件清单（文件名/列名/行数/样例）并入用户问题，供 Planner 感知
    effective_query = user_query
    if attach_ctx:
        effective_query = f"{user_query}\n\n{attach_ctx}"
    state = AgentState(
        session_id=_sid or uuid.uuid4().hex,
        user_query=effective_query,
        attachment_context=attach_ctx,
        conversation_history=history or [],
        force_full_rerun=force_full_rerun,
        max_replans=get_settings().max_replans,
    )
    # Skills：把**用户本次勾选**的技能正文渲染进 metadata，由 run_context 注入提示词。
    # 只认"仍存在且已启用"的技能（禁用=不参与），并受 skill_max_per_request 封顶，
    # 防止一次全选把上下文撑爆。技能层任何故障都不打断主流水线。
    _attach_skills(state, skill_ids)
    # EXPERT/01：勾选的内置专家 id 存进 metadata，由各 stage 按 expert_roster
    # 声明的适用节点注入指导。未勾选 = metadata 无该键 = 行为与以前一字不差。
    try:
        from .experts import resolve_experts
        valid_experts = resolve_experts(expert_ids)
        if valid_experts:
            state.metadata["expert_ids"] = valid_experts
    except Exception:
        pass  # 专家是增强项，故障不打断主流水线
    if plan_override:
        state.metadata["plan_override"] = plan_override
    return state


def _apply_plan_override(state: AgentState) -> bool:
    """P0-3：用户编辑后的计划直接生效，跳过 planner 首次规划。

    只接受合法 PlanModel；解析失败 fail-open 回退正常 planner，并记录原因。
    """
    raw = state.metadata.get("plan_override")
    if not raw:
        return False
    try:
        from .state import PlanModel

        plan = PlanModel.model_validate(raw)
        if not plan.steps:
            state.metadata["plan_override_error"] = "empty_plan"
            return False
        state.plan = plan
        state.metadata["plan_override_applied"] = True
        state.metadata["plan_override_pending"] = True
        return True
    except Exception as exc:
        state.metadata["plan_override_error"] = str(exc)[:300]
        return False


def _attach_skills(state: AgentState, skill_ids: list[str] | None) -> None:
    if not skill_ids:
        return
    try:
        from ....core.skills import get_skill_store

        store = get_skill_store()
        max_n = int(getattr(get_settings(), "skill_max_per_request", 8) or 8)
        valid: list[str] = []
        for sid in skill_ids:
            if not sid or sid in valid:
                continue
            item = store.get(sid, include_body=False)
            if item is not None and item.get("enabled", True):
                valid.append(sid)
            if len(valid) >= max_n:
                break
        text = store.render(valid)
        if text:
            state.metadata["skill_ids"] = valid
            state.metadata["skills_text"] = text
    except Exception:
        return  # 技能是增强项，坏了不能拖垮分析


# 连续相同 REPLAN（同计划步骤 + 同 replan_objectives）达到此数视为无进展，提前 FAIL
_REPLAN_MAX_STALL = 2


def _replan_key(state: AgentState) -> tuple:
    plan_tools = tuple(s.tool for s in (state.plan.steps if state.plan else []))
    objs = tuple(state.reflection.replan_objectives) if state.reflection else ()
    return (plan_tools, objs)


def _stall_after_replan(state: AgentState, prev_key: tuple | None,
                        stall: int) -> tuple[bool, tuple | None, int]:
    """REPLAN 之后是否判"无进展"。返回 ``(failed, prev_key, stall)``。

    同步与流式**共用**本函数——此前只有同步版有停滞检测，同一场景下两条路径
    结局不同（流式会空转到 safety 上限才 FAIL）。E4/04 的门禁 REPLAN 带的是
    数据事实缺口、且目标文本随事实变化，故**豁免**计数。
    """
    if state.metadata.get("gate_issues"):
        return False, _replan_key(state), stall
    key = _replan_key(state)
    stall = stall + 1 if key == prev_key else 0
    return stall >= _REPLAN_MAX_STALL, key, stall

def _should_supervisor_proxy(state: AgentState) -> bool:
    """Delegate to the supervisor's heuristic. Gracefully disables if the
    supervisor module is unavailable or its config flag is off."""
    try:
        from ....core.agents.data_analyst.supervisor import _should_supervisor
        return _should_supervisor(state)
    except Exception as exc:
        logger.debug(" Supervisor heuristic unavailable: %s", exc)
        return False


def _resolve_route(state: AgentState) -> AgentState:
    """ROUTE：输出意图 → mode + ExecutionPlan（供同步/流式共用）。"""
    try:
        from ....core.agents.data_analyst.modes import build_plan, detect_mode
        state.mode = detect_mode(state.user_query, state.context)
        state.intent = build_plan(state.user_query)
    except Exception:
        state.mode = "full"
    return state


def _try_iteration(state: AgentState) -> AgentState | None:
    """E3：命中「基于上一结果」且有会话数据集 → 增量执行（否则 None 回退全链）。

    E3/02：``force_full_rerun`` 为真直接回退；守卫不通过（如改期越界）也回退，
    并把原因写入 ``state.metadata["iteration_skip"]`` 供审计。
    """
    try:
        from ....core.agents.data_analyst.iteration import (
            deliver_iteration, is_followup, load_last_dataset,
        )
        if getattr(state, "force_full_rerun", False):
            state.metadata["iteration_skip"] = "force_full_rerun"
            return None
        if not is_followup(state.user_query):
            return None
        if not (getattr(state, "last_dataset", None) or load_last_dataset(state.session_id)):
            return None
        return deliver_iteration(state)
    except Exception as exc:
        state.metadata["iteration_skip"] = str(exc) or exc.__class__.__name__
        return None


def _attach_llm_fallbacks(state: AgentState) -> AgentState:
    """DEGRADE/01：把**本轮**（同 run_id）的 LLM 降级事件挂到 state.metadata。

    让 API/SSE 能明确说出"这次分析其实降级兜底了"，而不是靠人去读报告正文。
    同时附上最近一次 LLM 调用的 prompt_guard 状态（risk_score / warnings / action）。
    """
    try:
        from ...interfaces import fallback_events  # A: 经 core.interfaces 中转，解耦 infrastructure.llm.router

        events = fallback_events(run_id=state.session_id)
    except Exception:
        events = []
    state.metadata["llm_fallbacks"] = events
    state.metadata["degraded"] = bool(events)
    _attach_prompt_guard(state)
    return state


def _attach_prompt_guard(state: AgentState) -> None:
    """把最近一次 LLM 调用的 PromptGuard 结果写入 state.metadata。

    在 `_drive_sync` / `_stream_analysis_inner` 每次 yield 前随 `_attach_llm_fallbacks` 一起挂上，
    使 trace JSONL 末行 summary 能反映 prompt_guard 状态。线程无上下文时写入 passthrough 零值。
    """
    try:
        from ....infrastructure.llm.guard import get_guard_ctx

        gr = get_guard_ctx()
    except Exception:
        gr = None
    state.metadata["prompt_guard"] = {
        "risk_score": gr.risk_score if gr else 0.0,
        "warnings": gr.warnings if gr else [],
        "action": gr.action_taken if gr else "passthrough",
    }


def _finish_agent_loop(state: AgentState) -> AgentState:
    """AGENTLOOP/01 收尾：保留模型在 submit_report 写的**定稿**报告，只补非破坏性护栏。

    与 ``run_reporter`` 的区别：reporter 会用 LLM 重新生成报告（覆盖模型定稿），那会
    抹掉"模型自主交付"的语义。这里**不重生成**，只做四件非破坏性增强：
    ① 数字来源引用块 ② 图表内嵌 ③ 报告数字 lint ④ 溯源覆盖率埋点。
    全部 fail-open：任何一步故障都不影响模型报告交付。
    """
    # ① 数字来源引用块（每条数值 evidence → [src: step_id]）
    # best-effort 交付路径已由 run_reporter 追加过来源块（append_citations 非幂等），
    # 此处跳过避免"数字来源"重复两遍。
    if not state.metadata.get("agent_loop_best_effort_report"):
        try:
            from .sources import append_citations
            state.report = append_citations(state.report or "", state.analysis, state.tool_results)
        except Exception:
            pass
    # ② 图表内嵌（有图才追加；无图不留空标题）
    try:
        from .charts import collect_charts, embed_charts
        charts = collect_charts(state)
        if get_settings().auto_report_charts_enabled and not charts:
            try:
                from .report_viz import auto_charts
                charts = auto_charts(state, max_charts=get_settings().auto_report_charts_max)
            except Exception as _av_exc:
                logger.warning("agent loop 报告强制配图失败（fail-open）：%s", _av_exc)
        state.report = embed_charts(state.report or "", charts, state.session_id)
    except Exception:
        pass
    # ③ 报告正文数字 lint（warning 不阻断）
    try:
        from .verify_lint import run_lint
        _lint = run_lint(state)
        if _lint is not None:
            state.metadata["report_lint"] = _lint
            if _lint.get("low_confidence"):
                state.metadata.setdefault("warnings", []).append(
                    f"报告数字 lint 低置信度：命中率 {_lint.get('rate')}，"
                    f"未命中 {_lint.get('unmatched', [])[:5]}")
    except Exception:
        pass
    # ④ 溯源覆盖率埋点（与 eval 同一口径）
    try:
        from .sources import trace_coverage
        from ....infrastructure.observability.metrics import record_trace_coverage
        cov = trace_coverage(state.analysis.findings, state.tool_results)
        record_trace_coverage(cov["numeric_claims"], cov["traced_claims"])
    except Exception:
        pass
    # 终态：模型已交付定稿报告 → FINISH
    if state.status == "REPORT":
        state.status = "FINISH"
    return _attach_llm_fallbacks(state)


def _state_to_messages_proxy(state: AgentState) -> list[dict]:
    """从 AgentState 提取近似 messages 列表（用于 token 估算，不修改 schema）。

    代理 state.tool_results / context / plan / report / conversation_history，
    转成 {"role": ..., "content": ...} 格式的 dict 列表。
    """
    messages: list[dict] = []

    query = state.user_query
    if query:
        messages.append({"role": "user", "content": query})

    if state.context and hasattr(state.context, "model_dump"):
        messages.append({"role": "system", "content": str(state.context.model_dump())[:3000]})

    for tr in state.tool_results:
        if isinstance(tr, dict):
            content = str(tr.get("output", tr))
        else:
            content = str(getattr(tr, "output", tr))
        messages.append({"role": "tool", "content": content})

    if state.report:
        messages.append({"role": "assistant", "content": state.report})

    if state.plan and state.plan.steps:
        messages.append({"role": "system", "content": f"plan: {len(state.plan.steps)} steps"})

    for ch in state.conversation_history[-10:]:  # 只取最近 10 条
        if isinstance(ch, dict):
            messages.append({k: str(v)[:500] for k, v in ch.items()})
        else:
            messages.append({"content": str(ch)[:500]})

    return messages


def _drive_sync(state: AgentState) -> AgentState:
    """Context → Planner → Executor* → Analyst → Reflection（REPLAN→Planner）→ Reporter."""
    settings = get_settings()
    # CONVERSE/01：身份/寒暄/超范围问题走确定性对话快路径。
    # 必须在 run_context 之前短路——否则它会先跑一次完整规划再被轻终端截断，
    # 白耗 LLM 调用，也拿不到"零工具"的保证。
    if is_conversation_query(state.user_query):
        return terminal_conversation(state)
    # PIPELINE-WALL/01：起点设在驱动函数最顶部，覆盖整条 pipeline（含 context/planner），
    # 否则第一次循环前的耗时（mock 单轮即可达 2-3s）不计入总闸。
    _t0 = time.monotonic()
    state.status = "INIT"
    state = run_context(state)
    if state.status in ("ERROR", "CLARIFY"):
        # CLARIFY/01：澄清是一次对话回合的终点——等用户回答，不进 planner
        return _attach_llm_fallbacks(state)
    _resolve_route(state)
    _plan_override = _apply_plan_override(state)
    # E3/02：增量查询（"基于上一结果"）必须在单循环之前短路，否则 mode=full
    # 时 run_agent_loop 会抢占 _try_iteration 分支，导致迭代语义（增量执行、
    # 基线数据集演化、口径漂移检测）被模型自主循环吞掉。与 _stream_analysis_inner
    # 的既有顺序（先 _try_iteration 再单循环）保持一致。
    if not _plan_override:
        _it = _try_iteration(state)
        if _it is not None:
            return _it
    # AGENTLOOP/01：模型驱动的单循环执行器（可选，默认关）。开启且非 mock 时由模型
    # 每步自主决定调哪个工具，循环到模型 submit_report 交付。关闭 / mock / 故障一律
    # 返回 None → 走下方固定流水线（零影响）。轻模式（sql_only/quick_answer）不抢，
    # 仍走既有轻终端路径。python_code 也是专用路由（模型真写码 → 沙箱验证 → 交付
    # ```python 块），交给 deliver_python_code 而非单循环的通用报告。单循环拥有的是
    # 「full」主分析路径——「模型决定下一步」的价值正是在多步骤业务分析里。
    if state.mode == "full" and not _plan_override:
        try:
            from ....core.agents.data_analyst.agent_loop import run_agent_loop
            _loop = run_agent_loop(state)
            if _loop is not None:
                _check_budget(state, estimated=6000)
                return _finish_agent_loop(_loop)
        except Exception as exc:  # noqa: BLE001 — fail-open：回落固定流水线
            state.metadata["agent_loop_error"] = str(exc)[:300]

    from ....core.memory.compression import ContextCompressor, ContextOverflow, _compress_context

    prev_key: tuple | None = None
    stall = 0
    safety = 0
    while safety < 10:
        safety += 1
        # PIPELINE-WALL/01：整条流水线墙钟总闸（多轮 replan / 慢模型叠加）
        _wall_msg = _wall_deadline_exceeded(_t0)
        if _wall_msg:
            # 熔断 = 硬失败。run_reporter 末尾会无条件置 FINISH，先记下原始语义，
            # 拿到 best-effort 报告后再还原，避免"因墙钟失败"被 reporter 抹掉。
            _wall_status, _wall_err = "FAILED", _wall_msg
            state.status = _wall_status
            state.error = _wall_err
            logger.warning("%s", _wall_msg)
            _check_budget(state, estimated=6000)
            state = run_reporter(state)
            state.status, state.error = _wall_status, _wall_err
            state.metadata["pipeline_wall_deadline_hit"] = True
            return state
        _check_budget(state, estimated=8000)

        # 上下文窗口治理：防本轮起始已爆
        if get_settings().context_compression_enabled:
            max_ctx = get_settings().context_max_tokens
            msgs_proxy = _state_to_messages_proxy(state)
            if ContextCompressor.would_overflow(msgs_proxy, int(max_ctx * get_settings().context_compress_threshold)):
                state, _ = _compress_context(state)

        if state.metadata.pop("plan_override_pending", False):
            state.metadata["plan_override_used"] = True
        else:
            state = run_planner(state)
        # Dxx Supervisor：复杂问题（>=3 steps / 多维度）尝试拆分并行分析
        # 仅在首次规划时（非 REPLAN）触发，避免重复拆分的开销
        if safety == 1 and _should_supervisor_proxy(state):
            try:
                from ....core.agents.data_analyst.supervisor import run_supervisor
                state = run_supervisor(state)
                # SUPERVISOR-FOLD/01：supervisor 子报告结论回填主 state，
                # 否则 analysis.findings 恒为 0、Reflection/验收门禁无发现可审。
                try:
                    from .agent_loop import _merge_supervisor_findings
                    _merge_supervisor_findings(state)
                except Exception as _fold_exc:  # noqa: BLE001 — 回填故障放行
                    logger.warning("supervisor 结论回填异常（fail-open）: %s", _fold_exc)
                # SUPERVISOR-GATE/01：supervisor 路径此前直接 return，绕过
                # Reflection / 口径 / 验收门禁，r_anomaly 实测 reflection=None、
                # caliber 不跑。回填后已有 findings，这里补跑一次交付前复核，
                # 让 supervisor 交付与单循环共用同一套护栏。复核故障或 REPLAN
                # 都不阻断 supervisor 产出（fail-open），只把判定写进 metadata。
                try:
                    from .agent_loop import _delivery_reflection_gate
                    _delivery_reflection_gate(state)
                except Exception as _gate_exc:  # noqa: BLE001 — 复核故障放行
                    logger.warning("supervisor 交付前复核异常（fail-open）: %s", _gate_exc)
                    state.metadata["supervisor_delivery_gate_error"] = str(_gate_exc)[:300]
                return state
            except Exception as exc:
                logger.warning("Supervisor 失败，回落单线程流水线: %s", exc)
                state.metadata["supervisor_fallback_reason"] = str(exc)
        # python_code：模型真写码 → 沙箱验证 → 交付（避免 over-execute 报表）
        if state.mode == "python_code":
            try:
                from ....core.agents.data_analyst.pycode import deliver_python_code
                return deliver_python_code(state)
            except Exception:
                state.mode = "full"
        # execute all planned steps（P1-1：按依赖波次并发执行，单步时退化为顺序）
        state = run_executor_all(state)
        # ROUTE 轻模式：SQL/简短问答 → 裁剪 Analyst/Reflection/Reporter 重链
        if state.mode in ("sql_only", "quick_answer"):
            try:
                from ....core.agents.data_analyst.modes import terminal_quick, terminal_sql_only
                from .rigor import ensure_dq_disclosure
                return ensure_dq_disclosure(
                    terminal_sql_only(state) if state.mode == "sql_only" else terminal_quick(state))
            except Exception as exc:  # 轻终端故障则回退重链，绝不丢结果
                state.mode = "full"
                state.error = f"轻模式终态降级: {exc}"
        _check_budget(state, estimated=10000)
        # Self-Consistency：多次采样投票（除非 force_full_rerun / mock 模式）
        if settings.self_consistency_enabled and not state.metadata.get("force_full_rerun") and not settings.use_mock_llm:
            try:
                import asyncio
                bundle = asyncio.run(sample_analyst(state, n=settings.self_consistency_n))
                state.report = bundle.primary_report
                # 把 primary_state 的 analysis/reflection 同步回主 state
                if bundle.primary_state is not None:
                    state.analysis = bundle.primary_state.analysis
                    state.status = bundle.primary_state.status
                state.metadata["self_consistency"] = {
                    "n": len(bundle.all_reports),
                    "consensus_ratio": bundle.consensus.consensus_ratio,
                    "consensus_metrics_count": len(bundle.consensus.consensus_metrics),
                    "disagreement_metrics": [m.model_dump() if hasattr(m, "model_dump") else {"metric_name": m.metric_name, "value": m.value, "count": m.count} for m in bundle.consensus.disagreement_metrics],
                    "low_consistency": bundle.consensus.consensus_ratio < 0.5,
                }
                if bundle.consensus.consensus_ratio < 0.5:
                    state.metadata.setdefault("warnings", []).append(
                        f"低一致性 (ratio={bundle.consensus.consensus_ratio:.2f})；"
                        f"共识指标 {len(bundle.consensus.consensus_metrics)}，"
                        f"分歧指标 {len(bundle.consensus.disagreement_metrics)}"
                    )
            except Exception as exc:
                logger.warning("Self-Consistency 采样异常，降级单次 analyst: %s", exc)
                state.metadata["self_consistency_error"] = str(exc)
                state = run_analyst(state)
        else:
            state = run_analyst(state)
        state = run_reflection(state)

        # 上下文窗口治理：每次 Reflection 跑完后执行压缩
        if get_settings().context_compression_enabled:
            try:
                state, compress_stats = _compress_context(state)
                state.metadata["context_compression"] = compress_stats
            except ContextOverflow:
                state.status = "CONTEXT_OVERFLOW"
                state.error = "上下文溢出：压缩后仍超上限，请精简问题或新开对话"
                logger.warning("上下文窗口溢出（session=%s），触发 CONTEXT_OVERFLOW", state.session_id)
                return _attach_llm_fallbacks(state)
            except Exception:
                logger.warning("上下文压缩异常（已 fail-open，忽略）", exc_info=True)

            # CTX-ACT/01：LLM 主动上下文压缩。截断压缩跑完后，对已截断的旧 tool_result
            # 用 light-tier LLM 重写为语义摘要（关键指标+口径+下一步），提升压缩质量。
            # 默认关 + fail-open。skipped_mock / summarized 写 metadata 供 eval 用。
            try:
                from ....core.memory.active_compression import apply_active_compression
                _act = apply_active_compression(state)
                if _act.get("summarized") or _act.get("error"):
                    state.metadata["context_active_compression"] = _act
            except Exception:
                logger.warning("主动上下文压缩异常（fail-open，忽略）", exc_info=True)

        # CTX/01：手写 handoff note。压缩后 token 仍偏高时，额外生成一份五段结构化
        # 交接（目标/已做/发现/下一步/风险）给下一轮 Planner，对抗 Reflection"失忆"。
        # 断在哪：_compress_context 是截断式压缩，缩小了上下文但没为"下一步"留显式交接。
        # 非破坏性：只把 note 存进 metadata，不清空任何 state 字段；主链路读不到它时行为不变。
        # 开关：handoff_compression_enabled（默认关），且仅在 context_compression_enabled 时生效。
        # fail-open：任何异常都不影响主流水线。
        if (getattr(get_settings(), "handoff_compression_enabled", False)
                and getattr(get_settings(), "context_compression_enabled", True)):
            try:
                from ....core.memory.compression import ContextCompressor as _CC
                from .handoff import build_handoff_note
                _max_ctx = get_settings().context_max_tokens
                _ratio = float(getattr(get_settings(), "handoff_trigger_ratio", 0.6) or 0.6)
                _msgs = _state_to_messages_proxy(state)
                if _CC.count_messages_tokens(_msgs) > int(_max_ctx * _ratio):
                    _note = build_handoff_note(state)
                    if _note.get("markdown"):
                        state.metadata["handoff_note"] = _note
            except Exception:
                logger.warning("handoff note 生成异常（已 fail-open，忽略）", exc_info=True)

        if state.status == "REPORT":
            # GOALJUDGE/01：独立 Goal 判官反早停。Reflection 既当执行者又当裁判，易
            # 自评"够了"。Reporter 定稿前由独立上下文判官复核目标达成度：不满意且
            # goal-judge 独立额度未尽 → 追加一轮 REPLAN。默认关 + fail-open。
            if getattr(get_settings(), "goal_judge_enabled", False):
                try:
                    from .goal_judge import judge_goal, should_replan_from_judge
                    _verdict = judge_goal(state)
                    if _verdict is not None:
                        state.metadata["goal_judge"] = _verdict.model_dump()
                        _go, _why = should_replan_from_judge(state, _verdict)
                        if _go:
                            state.metadata["goal_judge_replans"] = int(
                                (state.metadata.get("goal_judge_replans") or 0)) + 1
                            state.metadata["goal_judge_replan_reason"] = _why
                            state.status = "REPLAN"
                            continue  # 回到 planner，带判官建议的下一目标
                except Exception as exc:  # fail-open：判官故障绝不打断交付
                    state.metadata["goal_judge_error"] = str(exc)[:200]
            _check_budget(state, estimated=6000)
            return run_reporter(state)
        if state.status in ("FAILED", "ERROR"):
            # produce a best-effort report even on failure
            _check_budget(state, estimated=6000)
            return run_reporter(state)
        # REPLAN → 无进展检测：连续同计划+同目标的 REPLAN 说明在空转，提前 FAIL
        if state.status == "REPLAN":
            failed, prev_key, stall = _stall_after_replan(state, prev_key, stall)
            if failed:
                state.status = "FAILED"
                state.error = "无进展循环：连续多次 REPLAN 的计划与目标均未改变"
                _check_budget(state, estimated=6000)
                return run_reporter(state)
            continue
        # REPLAN → loop back to planner
    state.status = "FAILED"
    state.error = "超过最大编排步数"
    return state


def run_analysis(session_id: str, user_query: str, history: list | None = None,
                 force_full_rerun: bool = False,
                 skill_ids: list[str] | None = None,
                 expert_ids: list[str] | None = None,
                 tool_overrides: dict[str, Callable] | None = None,
                 replay_mode: bool = False,
                 trace_dir: str | pathlib.Path | None = None,
                 plan_override: dict | None = None) -> AgentState:
    """Run the full analysis pipeline, emitting a persisted structured trace.

    ``tool_overrides`` / ``replay_mode`` 由 replay 与测试工具注入：

    - ``replay_mode=True``：跳过 context/planner/executor+ 预备段，
      直接从 ``state.plan``（由调用方在 state 上注入）进入 analyst 段。
      搭配 ``tool_overrides`` 使用，整段换用 mock 工具实现。
    - ``tool_overrides`` 非空时，在管道运行期间把它套在 REGISTRY 上，
      退出时恢复；不影响 REGISTRY 原值（即使抛异常也恢复）。
    - ``trace_dir``：指定 JSONL trace 文件的落盘目录；
      默认沿用 tracing 模块的 ``data/traces``。
    """
    from .response_cache import enabled as _cache_enabled, get_cached, put_cached
    from .semantic_cache import semantic_enabled as _semantic_enabled, get_semantic, put_semantic, has_parametric_values

    # INTERVIEW/01 ④：请求级缓存——同会话同问直接命中，省下整条链的 LLM 调用。
    # force_full_rerun 是"用户显式要求重算"，绕过缓存并刷新它。
    # 增量 query（is_followup）不走**语义**缓存：增量检测依赖当前数据集状态做
    # guard，命中缓存的其他调用结果（全链回退 / 增量执行）会导致错配——同一文本
    # 增量意图的 guard 结果因数据集演化而不同，必须实时走 _try_iteration。
    # 含参数化 query（数字/期间 → 同模板仅参数不同时 cosine 仍会很高）也跳过：
    # 否则"2024年总营收"会命中"2025年总营收"的缓存（业务上不可接受）。
    _is_followup = False
    try:
        from .iteration import is_followup as _is_followup_fn
        _is_followup = _is_followup_fn(user_query)
    except Exception:
        pass
    _is_parametric = has_parametric_values(user_query)
    _skip_semantic = _is_followup or _is_parametric
    # CONVERSE/01：对话快路径必须**绕过两级缓存**（读与写都不参与）。
    # 否则一次早期"你是谁"跑出的重链报告被缓存后，之后永远返回那份 177 秒的
    # 旧结果，快路径改不动已落库的旧答案。
    _is_conversation = is_conversation_query(user_query)

    if _is_conversation:
        state = _new_state(session_id, user_query, history, force_full_rerun, skill_ids,
                           expert_ids, plan_override)
        with trace_run(run_id=state.session_id):
            final = terminal_conversation(state)
        _attach_llm_fallbacks(final)
        checkpoint_save(final)  # 可回放/可续跑（best-effort）
        return final

    if _cache_enabled() and not force_full_rerun and session_id and not _is_followup and not plan_override:
        cached = get_cached(session_id, user_query)
        if cached:
            try:
                hit = AgentState.model_validate(cached)  # 重建新对象，避免共享可变状态
                hit.metadata["cache_hit"] = True
                hit.metadata["cache_key"] = "resp"
                return hit
            except Exception:
                pass  # 反序列化失败 → 当作未命中

    # ---- Semantic 缓存（exact-match 未命中时再走语义）----
    if _semantic_enabled() and not force_full_rerun and session_id and not _skip_semantic and not plan_override:
        hit = get_semantic(session_id, user_query)
        if hit is not None:
            hit.metadata["cache_key"] = "semantic"
            return hit

    state = _new_state(session_id, user_query, history, force_full_rerun, skill_ids,
                       expert_ids, plan_override)
    with trace_run(run_id=state.session_id):
        # HOOK/01：UserPromptSubmit 挂点（观测类，不改写 query）。默认关；hook 故障 fail-open。
        if getattr(get_settings(), "harness_hooks_enabled", False):
            try:
                from ....core.harness.hooks import emit_user_prompt_submit
                emit_user_prompt_submit(state.user_query, session_id, state.metadata)
            except Exception:
                pass
        # 编排节点抛出的异常（畸形模型输出、上游 5xx、依赖缺失…）**必须**收敛成
        # status=ERROR，而不是裸穿透 `run_analysis`：否则一次调用就把调用方（API / eval
        # runner）整体打挂 —— 实测一次真实 eval 重跑因此丢掉了全部 7 条已跑基线。
        # 这里是**最后一道网**；能用状态表达的错误应在各节点内处理。
        try:
            final = _drive_sync(state)
        except Exception as exc:
            logger.exception("分析流水线异常终止")
            state.status = "ERROR"
            state.error = f"{type(exc).__name__}: {exc}"
            state.metadata["aborted_by_exception"] = type(exc).__name__
            final = state
    _attach_llm_fallbacks(final)  # DEGRADE/01：降级对调用方可见
    # HOOK/01：Stop 挂点（循环终态观测）。默认关；fail-open。
    if getattr(get_settings(), "harness_hooks_enabled", False):
        try:
            from ....core.harness.hooks import emit_stop
            emit_stop(final.status, final.session_id, final.metadata)
        except Exception:
            pass
    checkpoint_save(final)  # 可回放/可续跑（best-effort）
    if _cache_enabled() and final.status == "FINISH":
        put_cached(final.session_id, user_query, final)
    # 语义缓存与响应缓存并列（两条独立路径，分别按各自规则准入/淘汰）
    try:
        put_semantic(final.session_id, user_query, final)
    except Exception:
        pass
    return final


def resume_analysis(session_id: str, user_query: str | None = None,
                    history: list | None = None) -> AgentState:
    """Resume/retry a session.

    * No checkpoint or already FINISH → run fresh (same session).
    * An unfinished checkpoint (ERROR/FAILED…) is retried under the same
      session id; the memory layer carries the prior objective/results, so the
      retry effectively continues from where the run left off.
    """
    state = checkpoint_load(session_id)
    if state is not None and state.status == "FINISH":
        return state
    if state is not None and state.status == "CLARIFY" and not (user_query or "").strip():
        # CLARIFY/01：没有新信息就原样返回澄清状态；否则会重跑 Context → 再次反问（死循环）
        return state
    query = (user_query or (state.user_query if state else "")).strip()
    if not query:
        raise ValueError("resume_analysis 需要 user_query 或已存在的会话目标")
    return run_analysis(session_id, query, history)


# 终端态：到达这些状态后本次运行不再继续，需要落盘（与 run_analysis 一致）
_TERMINAL_STATUSES = frozenset({"FINISH", "FAILED", "ERROR", "CLARIFY", "CONTEXT_OVERFLOW"})


def stream_analysis(session_id: str, user_query: str, history: list | None = None,
                    force_full_rerun: bool = False,
                    skill_ids: list[str] | None = None,
                    expert_ids: list[str] | None = None,
                    plan_override: dict | None = None) -> Iterator[AgentState]:
    """Yield a state snapshot after each node, wrapped in a persisted trace run.

    EXPORT/01：流式路径同样必须在终端态落 checkpoint。此前 ``stream_analysis``
    只在生成器里 yield、从不调 ``checkpoint_save``，导致前端（唯一走 SSE 的入口）
    跑完一次分析后，``/analyze/export`` ``/analyze/trace`` ``/analyze/artifacts``
    以及 ``resume_analysis`` 全部 404——界面上"导出"按钮点了必失败。
    这里用 try/finally 兜底：正常跑完、抛错、甚至客户端中途断连（GeneratorExit），
    只要已经推进到终端态就保存；中途中断（非终端态）不保存，避免半截状态被当成成品。
    """
    from .response_cache import enabled as _cache_enabled, put_cached
    from .semantic_cache import put_semantic as _put_semantic

    last: AgentState | None = None
    # TRACE/02：把内层生成器钉在**同一个 contextvars.Context** 里驱动。
    #
    # 为什么必须这样：``trace_run.__enter__`` 是在内层生成器体内执行的，而 SSE 路径
    # 由 Starlette ``StreamingResponse`` → ``anyio.to_thread.run_sync`` 驱动——每次
    # ``next()`` 都在**事件循环 context 的新副本**里跑。于是 tracer 只在"第一次
    # next() 的那个副本"里可见，首个 yield 之后 ``@trace`` 退化成自建
    # ``Tracer(persist=False)``：span 只进内存 ``_RECENT``，``trace_run.__exit__``
    # 时 ``persist()`` 因 spans 为空直接返回 → ``data/traces/{run_id}.jsonl``
    # 永远不生成（真实评测实测 spans=0）。
    #
    # ``Context.run`` 把线程当前 context **换成本对象**（不是拷贝），因此在
    # ``ctx.run(next, inner)`` 内做的 ``set`` 会保留在 ``ctx`` 上，跨 yield 边界
    # 持续可见；线程切换（anyio worker thread）也不影响，因为换的是 context
    # 而非线程本地槽位。同步路径 ``run_analysis`` 无 yield 边界，本来就正常。
    ctx = contextvars.copy_context()
    inner = _stream_analysis_inner(session_id, user_query, history,
                                   force_full_rerun, skill_ids, expert_ids, plan_override)
    try:
        while True:
            try:
                snap = ctx.run(next, inner)
            except StopIteration:
                break
            last = snap
            yield snap
    except Exception as exc:
        # 与同步路径 run_analysis（本文件上方 try/except 收敛为 status=ERROR）对齐。
        # 流式路径此前**没有**这层网：planner 抛 ModelOutputError 会直接穿透 ASGI，
        # SSE 连接死掉、前端收不到任何错误帧（只有"连接已断开"）。
        # GeneratorExit / 客户端断连是 BaseException，不会被这里吞掉。
        logger.exception("流式分析流水线异常终止")
        st = last if last is not None else _new_state(
            session_id, user_query, history, force_full_rerun, skill_ids, expert_ids)
        st.status = "ERROR"
        st.error = f"{type(exc).__name__}: {exc}"
        st.metadata["aborted_by_exception"] = type(exc).__name__
        last = _attach_llm_fallbacks(st)
        yield last
    finally:
        # 客户端中途断连 / 提前退出时把内层生成器收掉：让 ``with trace_run(...)``
        # 的 ``__exit__`` 在**同一个 ctx** 里执行，``reset(token)`` 不再抛
        # "created in a different Context"，span 也能正常 persist。
        try:
            ctx.run(inner.close)
        except Exception:
            logger.debug("内层流式生成器关闭异常（忽略）", exc_info=True)
        if last is not None and last.status in _TERMINAL_STATUSES:
            checkpoint_save(last)  # 可回放/可续跑（best-effort）
            if _cache_enabled():
                try:
                    put_cached(last.session_id, user_query, last)
                except Exception:
                    pass
            # 语义缓存与响应缓存并列
            try:
                _put_semantic(last.session_id, user_query, last)
            except Exception:
                pass


def _stream_analysis_inner(session_id: str, user_query: str, history: list | None = None,
                           force_full_rerun: bool = False,
                           skill_ids: list[str] | None = None,
                           expert_ids: list[str] | None = None,
                           plan_override: dict | None = None) -> Iterator[AgentState]:
    """Yield a state snapshot after each node, wrapped in a persisted trace run."""
    # 名字对齐同步路径（run_analysis）：本模块的开关叫 semantic_enabled，
    # 只有 response_cache 才叫 enabled。此处曾误写成 enabled → ImportError 直接
    # 打穿流式入口（前端只看到"流程异常终止"），故不导入本函数用不到的 put_semantic。
    from .semantic_cache import semantic_enabled as _semantic_enabled, get_semantic

    # CONVERSE/01：流式路径同样先出 INIT 帧，再走确定性对话快路径。
    # 前端据此立即渲染"对话中"，随后 FINISH 帧带 report 落底。
    if is_conversation_query(user_query):
        state = _new_state(session_id, user_query, history, force_full_rerun, skill_ids,
                           expert_ids, plan_override)
        state.status = "INIT"
        # 用独立快照发 INIT 帧：后面 terminal_conversation 会原地改同一个 state，
        # 共用引用会让首帧状态被终态覆盖（下游拿到的 INIT 帧其实已是 FINISH）。
        yield state.model_copy(deep=True)
        with trace_run(run_id=state.session_id):
            yield _attach_llm_fallbacks(terminal_conversation(state))
        return

    # ---- Semantic 缓存（流式入口同样要快）----
    if _semantic_enabled() and not force_full_rerun and session_id and not plan_override:
        hit = get_semantic(session_id, user_query)
        if hit is not None:
            hit.metadata["cache_key"] = "semantic"
            yield hit
            return

    state = _new_state(session_id, user_query, history, force_full_rerun, skill_ids,
                       expert_ids, plan_override)
    # PIPELINE-WALL/01：与 _drive_sync 一致，起点覆盖 context 段。
    _t0 = time.monotonic()
    with trace_run(run_id=state.session_id):
        state.status = "INIT"
        yield state
        state = run_context(state)
        _resolve_route(state)
        _plan_override = _apply_plan_override(state)
        yield _attach_llm_fallbacks(state)
        if state.status in ("ERROR", "CLARIFY"):
            # 澄清帧同样要 attach（否则"降级后反问"时降级不可见）
            return
        if not _plan_override:
            _it = _try_iteration(state)
            if _it is not None:
                yield _attach_llm_fallbacks(_it)
                return

        # AGENTLOOP/01：流式路径同样接入模型驱动单循环（与 _drive_sync 一致）。
        # 逐帧进度：run_agent_loop 每执行完一个真实工具回调 on_step，我们把状态
        # 快照推入队列；下方消费循环逐帧 yield，前端"执行一条、显示一条"动态下翻
        # （对标 Codex/WorkBuddy 逐步执行可见性）。若先 yield 再判 mock，回落流水线时
        # 会多发一帧 tool_results 为空的 EXECUTE（踩空），故用哨兵区分"真走循环"。
        # 关闭 / mock / 故障返回 None → 回落下方固定流水线（零影响）。
        # 与 _drive_sync 同口径：仅 full 主分析路径走单循环。python_code/sql_only/
        # quick_answer 是专用确定性交付路由，不被单循环拦截。
        if state.mode == "full" and not _plan_override:
            try:
                from ....core.agents.data_analyst.agent_loop import run_agent_loop
                import queue as _queue
                _SENTINEL = object()
                _frames: _queue.Queue = _queue.Queue()

                def _on_step(snap_state) -> None:
                    """工具执行完的回调：推一帧快照给消费循环（fail-open）。"""
                    try:
                        snap = snap_state.model_copy(deep=True)
                        snap.status = "EXECUTE"
                        snap.metadata["agent_loop_active"] = True
                        _frames.put(snap)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("agent loop 帧队列推送异常（忽略）: %s", exc)

                try:
                    _loop = run_agent_loop(state, on_step=_on_step)
                finally:
                    # 无论循环成功/返回 None/抛异常，都保证哨兵入队，否则消费循环
                    # 会永远阻塞在 _frames.get()（挂死整个流式请求）。
                    _frames.put(_SENTINEL)
                if _loop is not None:
                    state.metadata["agent_loop_active"] = True
                    # 逐帧消费：每帧独立 attach，前端按序渲染工具调用
                    while True:
                        item = _frames.get()
                        if item is _SENTINEL:
                            break
                        _check_budget(item, estimated=6000)
                        yield _attach_llm_fallbacks(item)
                    _check_budget(_loop, estimated=6000)
                    yield _attach_llm_fallbacks(_finish_agent_loop(_loop))
                    return
                state.metadata.pop("agent_loop_active", None)
            except Exception as exc:  # noqa: BLE001 — fail-open：回落固定流水线
                state.metadata["agent_loop_error"] = str(exc)[:300]
                # 兜底：若 _on_step 已推帧但循环中途崩了，哨兵可能已被 finally 推过
                # 但帧滞留队列 → 排空剩余帧再回落，避免前端漏帧
                try:
                    while not _frames.empty():
                        item = _frames.get_nowait()
                        if item is _SENTINEL:
                            break
                        yield _attach_llm_fallbacks(item)
                except Exception:
                    pass

        from ....core.memory.compression import ContextCompressor, ContextOverflow, _compress_context

        safety = 0
        prev_key: tuple | None = None
        stall = 0
        while safety < 10:
            safety += 1
            # PIPELINE-WALL/01：整条流水线墙钟总闸（与 _drive_sync 同一判定）
            _wall_msg = _wall_deadline_exceeded(_t0)
            if _wall_msg:
                _wall_status, _wall_err = "FAILED", _wall_msg
                state.status = _wall_status
                state.error = _wall_err
                logger.warning("%s", _wall_msg)
                _check_budget(state, estimated=6000)
                state = run_reporter(state)
                state.status, state.error = _wall_status, _wall_err
                state.metadata["pipeline_wall_deadline_hit"] = True
                yield _attach_llm_fallbacks(state)
                return
            _check_budget(state, estimated=8000)

            # 上下文窗口治理：防本轮起始已爆
            if get_settings().context_compression_enabled:
                max_ctx = get_settings().context_max_tokens
                msgs_proxy = _state_to_messages_proxy(state)
                if ContextCompressor.would_overflow(msgs_proxy, int(max_ctx * get_settings().context_compress_threshold)):
                    state, _ = _compress_context(state)

            if state.metadata.pop("plan_override_pending", False):
                state.metadata["plan_override_used"] = True
            else:
                state = run_planner(state)
            yield _attach_llm_fallbacks(state)
            # python_code：模型真写码 → 沙箱验证 → 交付
            if state.mode == "python_code":
                try:
                    from ....core.agents.data_analyst.pycode import deliver_python_code
                    state = deliver_python_code(state)
                    yield _attach_llm_fallbacks(state)
                    return
                except Exception:
                    state.mode = "full"
            # execute all planned steps（P1-1：按依赖波次并发执行）
            # 流式路径用逐步版本：每个工具步骤完成即 yield 一帧 EXECUTE 快照。
            # 此前用 run_executor_all（黑盒）→ SSE 永远没有 EXECUTE 帧，
            # 前端「执行完成 · 0 个工具」、时间线无工具步骤卡片，均源于此。
            for _exec_snap in iter_executor_all(state):
                yield _attach_llm_fallbacks(_exec_snap)
            # sql_only / quick_answer：裁剪 Analyst/Reflection/Reporter 重链
            if state.mode in ("sql_only", "quick_answer"):
                try:
                    from ....core.agents.data_analyst.modes import terminal_quick, terminal_sql_only
                    from .rigor import ensure_dq_disclosure
                    state = ensure_dq_disclosure(
                        terminal_sql_only(state) if state.mode == "sql_only"
                        else terminal_quick(state))
                    yield _attach_llm_fallbacks(state)
                    return
                except Exception:
                    state.mode = "full"
            _check_budget(state, estimated=10000)
            state = run_analyst(state)
            yield _attach_llm_fallbacks(state)
            state = run_reflection(state)

            # 上下文窗口治理：每次 Reflection 跑完后执行压缩
            if get_settings().context_compression_enabled:
                try:
                    state, compress_stats = _compress_context(state)
                    state.metadata["context_compression"] = compress_stats
                except ContextOverflow:
                    state.status = "CONTEXT_OVERFLOW"
                    state.error = "上下文溢出：压缩后仍超上限，请精简问题或新开对话"
                    logger.warning("上下文窗口溢出（session=%s），触发 CONTEXT_OVERFLOW", state.session_id)
                    yield _attach_llm_fallbacks(state)
                    return
                except Exception:
                    logger.warning("上下文压缩异常（已 fail-open，忽略）", exc_info=True)

            yield _attach_llm_fallbacks(state)
            if state.status == "REPORT":
                _check_budget(state, estimated=6000)
                state = run_reporter(state)
                yield _attach_llm_fallbacks(state)
                return
            if state.status in ("FAILED", "ERROR", "CONTEXT_OVERFLOW"):
                _check_budget(state, estimated=6000)
                if state.status != "CONTEXT_OVERFLOW":
                    state = run_reporter(state)
                    yield _attach_llm_fallbacks(state)
                return
            # 无进展检测：与 _drive_sync 共用同一判定，避免两条路径结局不一致
            if state.status == "REPLAN":
                failed, prev_key, stall = _stall_after_replan(state, prev_key, stall)
                if failed:
                    state.status = "FAILED"
                    state.error = "无进展循环：连续多次 REPLAN 的计划与目标均未改变"
                    _check_budget(state, estimated=6000)
                    state = run_reporter(state)
                    yield _attach_llm_fallbacks(state)
                    return
        state.status = "FAILED"
        yield state


async def stream_analysis_async(session_id: str, user_query: str, history: list | None = None,
                                force_full_rerun: bool = False,
                                skill_ids: list[str] | None = None,
                                expert_ids: list[str] | None = None,
                                plan_override: dict | None = None) -> AsyncGenerator[AgentState, None]:
    for snap in stream_analysis(session_id, user_query, history, force_full_rerun,
                                skill_ids, expert_ids, plan_override):
        yield snap


# --------------------------------------------------------------------------- #
# Optional LangGraph definition
# --------------------------------------------------------------------------- #
def build_graph():
    """Build a LangGraph ``StateGraph`` mirroring the manual driver.

    Requires ``langgraph``. The manual ``run_analysis`` above is the default
    path; this exists for teams that deploy the graph on a LangGraph server or
    want to visualise / add checkpointers.
    """
    try:
        from langgraph.graph import StateGraph, END
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("langgraph 未安装，无法构建图；请使用 run_analysis") from exc

    g = StateGraph(AgentState)

    def _ctx(s): return run_context(s)
    def _plan(s): return run_planner(s)
    def _exec(s): return run_executor(s)
    def _ana(s): return run_analyst(s)
    def _refl(s): return run_reflection(s)
    def _rep(s): return run_reporter(s)

    g.add_node("context", _ctx)
    g.add_node("planner", _plan)
    g.add_node("executor", _exec)
    g.add_node("analyst", _ana)
    g.add_node("reflection", _refl)
    g.add_node("reporter", _rep)

    g.set_entry_point("context")
    g.add_edge("context", "planner")

    def _after_exec(s):
        return "analyst" if s.status in ("ANALYZE",) else "executor"

    g.add_conditional_edges("executor", _after_exec)
    g.add_edge("planner", "executor")
    g.add_edge("analyst", "reflection")

    def _after_refl(s):
        if s.status == "REPORT":
            return "reporter"
        if s.status == "REPLAN":
            return "planner"
        return END

    g.add_conditional_edges("reflection", _after_refl)
    g.add_edge("reporter", END)
    return g.compile()
