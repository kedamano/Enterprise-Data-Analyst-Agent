"""AGENTLOOP/01：模型驱动的单循环执行器（borrowed from learn-claude-code s01_agent_loop）。

断在哪：现有六节点流水线由**代码写死**编排（planner→executor→analyst→reflection→reporter），
模型只在每个节点内部做局部决策，节点之间的调度路径是固定的。s01 的 insight 是：
**让模型自己拿方向盘** —— 单循环 ``while: LLM 决定调哪个工具 → 执行 → 观察结果 → 喂回``，
模型每步自主决定"下一步调什么 / 传什么参数 / 何时结束"。

ORCH/01：原六节点的每个节点被做成**编排工具**（``make_plan`` / ``execute_plan`` /
``analyze_findings`` / ``reflect_quality``），模型在单循环里自主决定何时调哪一个——
节点不再是写死顺序，而是模型方向盘上的档位。MockLLM 也靠 ``_stage_agent_loop``
确定性脚本驱动同一条循环，离线 eval 不再短路回流水线。

本模块提供一个**可选执行器**（``run_agent_loop``）：仅在 ``agent_loop_enabled=True``
时启用；关闭时 graph 走现有流水线（零影响）。

**复用全部既有护栏**：工具调用一律走 ``execute_tool`` —— rate limit、RBAC、PreToolUse
hook、重试、审计、上下文裁剪全部生效。本模块只负责"让模型决定调哪个"，不绕过任何门禁。

三条纪律：
- **默认关**：``agent_loop_enabled=False``，关时 ``run_agent_loop`` 直接返回 None，
  graph 回落现有流水线。
- **fail-open**：循环内任何异常都不 500；超出最大迭代/工具崩溃时产出 best-effort 报告。
- **模型自由，护栏不动**：模型可自由选择工具与参数，但每一步仍过 ``execute_tool`` 的
  全部护栏（权限/限流/hook/审计）。自由度在"调度"，不在"越权"。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from ....config import get_settings
from .state import AgentState

logger = logging.getLogger("da.agents.agent_loop")

# 编排工具（ORCH/01）：把原六节点流水线的每个节点暴露成模型可调用的工具。
# 模型在单循环里自主决定"先规划 / 再执行 / 再分析 / 再反思 / 交付"，节点不再是
# 代码写死的顺序——它们成了模型方向盘上的档位。复用 node 函数 => 全部护栏
# （grounding / 验收门禁 / sql_ast_guard / trace span）原样生效。
ORCH_PLAN = "make_plan"
ORCH_EXECUTE = "execute_plan"
ORCH_ANALYZE = "analyze_findings"
ORCH_REFLECT = "reflect_quality"
ORCHESTRATION_TOOLS = (ORCH_PLAN, ORCH_EXECUTE, ORCH_ANALYZE, ORCH_REFLECT)

# 交付工具（模型用它显式结束循环并给出报告）。不进 TOOL_SPECS —— 它是循环控制信号，
# 不是真实数据工具（不执行任何计算）。
FINISH_TOOL = "submit_report"

# 循环内 LLM 调用的有界重试（网络抖动/限流时不立刻放弃模型方向盘）。
LOOP_LLM_RETRIES = 2

_SYSTEM = (
    "你是数据分析 agent，拥有以下工具。请自主决定每一步调用哪个工具、传什么参数，"
    "以回答用户问题。每轮只能调用一个工具。除了真实数据工具，你还可以调用编排工具"
    f"（{ORCH_PLAN} 生成分析计划 / {ORCH_EXECUTE} 执行计划里的全部数据步骤 / "
    f"{ORCH_ANALYZE} 归纳发现 / {ORCH_REFLECT} 质量复核），由你决定何时调用哪一个。"
    "收集到足够证据后，调用 "
    f"{FINISH_TOOL} 工具交付最终报告（report 字段写完整的中文 Markdown 报告，"
    "含结论、关键数字及其来源步骤、口径与缺口披露）。不要凭空编造数字。"
)


# 编排工具的 OpenAI function schema（与真实数据工具并列进协议层 tools=[...]）。
_ORCH_SCHEMAS: dict[str, dict[str, Any]] = {
    ORCH_PLAN: {
        "description": "生成（或重规划）一份结构化分析计划，包含若干数据步骤。"
                       "首次分析或反思要求 REPLAN 时调用。",
        "parameters": {"type": "object", "properties": {}},
    },
    ORCH_EXECUTE: {
        "description": "按依赖波次执行当前计划里的全部数据步骤（SQL / 画像 / Python 等），"
                       "真实工具护栏全部生效。计划生成后调用。",
        "parameters": {"type": "object", "properties": {}},
    },
    ORCH_ANALYZE: {
        "description": "基于已执行的工具结果归纳结构化发现（findings + evidence）。",
        "parameters": {"type": "object", "properties": {}},
    },
    ORCH_REFLECT: {
        "description": "对当前发现做质量复核，返回 PASS / REPLAN / FAIL 决策。",
        "parameters": {"type": "object", "properties": {}},
    },
}


def _available_tools(state: AgentState) -> list[str]:
    """可选工具名单：可规划工具（排除 generate_report 等不可规划项）。"""
    from ....core.tools.specs import NOT_PLANNABLE_TOOLS, TOOL_SPECS
    names = [n for n in TOOL_SPECS if n not in NOT_PLANNABLE_TOOLS]
    try:
        from .tool_drawer import open_drawer
        names = open_drawer(state.user_query, names)
    except Exception:
        pass  # 抽屉故障 → 用全量可规划名单（fail-open）
    return names


def _openai_tools(tool_names: list[str]) -> list[dict[str, Any]]:
    """把工具 spec + 编排工具转成协议层 ``tools=[...]``；末尾追加 submit_report。"""
    from ....core.tools.specs import TOOL_SPECS

    out: list[dict[str, Any]] = []
    for name in tool_names:
        spec = TOOL_SPECS.get(name)
        if spec is None:
            continue
        schema = spec.input_schema or {"type": "object", "properties": {}}
        out.append({
            "type": "function",
            "function": {
                "name": name,
                "description": (spec.description or "")[:400],
                "parameters": schema,
            },
        })
    for name in ORCHESTRATION_TOOLS:
        sch = _ORCH_SCHEMAS[name]
        out.append({
            "type": "function",
            "function": {
                "name": name,
                "description": sch["description"],
                "parameters": sch["parameters"],
            },
        })
    out.append({
        "type": "function",
        "function": {
            "name": FINISH_TOOL,
            "description": "交付最终分析报告并结束循环。所有工具调用完毕后必须调用本工具。",
            "parameters": {
                "type": "object",
                "properties": {
                    "report": {"type": "string", "description": "完整的中文 Markdown 分析报告"},
                },
                "required": ["report"],
            },
        },
    })
    return out


def _is_orchestration(name: str) -> bool:
    return name in ORCHESTRATION_TOOLS


def _run_orchestration(name: str, state: AgentState,
                       on_step: Optional[Callable[[AgentState], None]] = None) -> None:
    """把编排工具调用分派到对应流水线节点（原地改 state）。

    复用 node 函数意味着 trace span / grounding / 验收门禁 / sql 守卫 / 上下文
    预算等所有既有护栏原样生效——单循环只是换了"谁按下开关"，没换机器。
    """
    from .nodes import run_analyst, run_executor_all, run_planner, run_reflection

    if name == ORCH_PLAN:
        run_planner(state)
    elif name == ORCH_EXECUTE:
        # 逐帧执行：execute_plan 用流式执行器，每完成一个数据步骤回调一次
        # on_step，前端"执行一条显示一条"的可见性不因换成编排工具而退化
        # （否则整个执行阶段坍缩成单帧，SSE 只在末尾收到一帧）。
        from .nodes import iter_executor_all
        for snap in iter_executor_all(state):
            # 过滤空帧：iter_executor_all 会在执行器启动时 yield 一帧 tool_results
            # 为空的快照（流式路径消费它做"阶段启动"信号）。SSE 前端的口径是
            # "每个 EXECUTE 帧至少带一个已完成工具"，空帧在前端会被当成"工具数为 0"，
            # 故这里跳过（非空帧照发）。fail-open：不因过滤逻辑异常影响执行。
            if not snap.tool_results:
                continue
            if on_step is not None:
                on_step(snap)
    elif name == ORCH_ANALYZE:
        run_analyst(state)
    elif name == ORCH_REFLECT:
        run_reflection(state)
    else:  # pragma: no cover — 上层已用 _is_orchestration 过滤
        raise ValueError(f"未知的编排工具：{name}")


def _render_history(state: AgentState) -> list[dict[str, Any]]:
    """把已有工具调用历史渲染成循环上下文（供模型观察上一步结果）。"""
    history: list[dict[str, Any]] = []
    for tr in getattr(state, "tool_results", []) or []:
        try:
            history.append({
                "step_id": tr.step_id,
                "tool": tr.tool,
                "status": tr.status,
                "input": tr.input,
                "output": tr.output,
                "error": tr.error,
            })
        except Exception:
            continue
    return history


def _reflection_decision_value(state: AgentState) -> str:
    """取当前 reflection 决策的字符串值（'PASS'/'REPLAN'/'FAIL'）。

    注意 Python 3.11+ 的 str(StrEnum) 返回 'ReflectionDecision.PASS' 而非 'PASS'，
    必须取 .value（与 graph.py 同一纪律）。
    """
    raw = getattr(getattr(state, "reflection", None), "decision", None)
    if raw is None:
        return ""
    return str(getattr(raw, "value", raw))


def _render_orch_history(state: AgentState) -> list[dict[str, Any]]:
    """读取编排工具调用历史（make_plan/execute_plan/... 已调过哪些）。

    编排工具不进 tool_results（它们操作 state 本身，不是数据步骤），mock 脚本
    据此判断"下一档该挂哪个"。
    """
    return list(state.metadata.get("agent_loop_orch_calls") or [])


def run_agent_loop(
    state: AgentState,
    on_step: Optional[Callable[[AgentState], None]] = None,
) -> Optional[AgentState]:
    """模型驱动的单循环执行器。返回更新后的 state；不可用/关闭返回 None（graph 回落）。

    ``on_step``：每执行完一个真实工具后回调（传入当前 state），供流式路径逐帧
    yield 进度快照——前端据此"执行一条、显示一条"动态下翻，而非只在头尾各拿一帧。
    回调异常不阻断循环（fail-open）。

    ORCH/01：mock 模式下 MockLLM 靠 ``_stage_agent_loop`` 确定性脚本驱动循环，
    与真实 LLM 共用同一条 ``while`` 路径——离线 eval 也走单循环，不再短路。
    """
    settings = get_settings()
    if not getattr(settings, "agent_loop_enabled", False):
        return None

    from ....infrastructure.llm.router import get_llm
    from ...prompts import build_user_message
    from ....core.tools import execute_tool

    llm = get_llm()
    if not hasattr(llm, "complete_with_tools"):
        return None

    tool_names = _available_tools(state)
    tools = _openai_tools(tool_names)
    if not tools:
        return None

    max_iter = int(getattr(settings, "agent_loop_max_iterations", 24) or 24)
    # mock 脚本 5 轮即可跑完（plan→execute→analyze→reflect→submit），无需 24 轮。
    # 但保留真实 LLM 默认 24 的余量（模型可能中途多调几个数据工具）。
    if settings.use_mock_llm and max_iter < 8:
        max_iter = 8
    goal = (getattr(state.context, "objective", "") if state.context else "") \
        or state.user_query

    def _notify(_snap: Optional[AgentState] = None) -> None:
        if on_step is None:
            return
        try:
            # _snap 参数：iter_executor_all 逐帧传过来的（同一 state 原地演进），
            # 真实数据工具路径忽略它、用外层闭包的 state。两者等价（同一对象）。
            on_step(state)
        except Exception as exc:  # noqa: BLE001 — 逐帧回调故障不影响循环
            logger.debug("agent loop on_step 回调异常（忽略）: %s", exc)

    def _decide(system: str, user: str, tools: list[dict[str, Any]],
                iteration: int = 0) -> dict[str, Any]:
        """单轮 LLM 决策，带有界重试。全部失败则抛出（由外层按 no_action/fail-open 处理）。"""
        last_exc: Exception | None = None
        for attempt in range(LOOP_LLM_RETRIES + 1):
            try:
                return llm.complete_with_tools(
                    system, user, tools, tool_choice="auto", stage="agent_loop",
                )
            except Exception as exc:  # noqa: BLE001 — 网络抖动/限流先重试
                last_exc = exc
                logger.warning("agent loop 第 %d 轮 LLM 调用失败（%d/%d）: %s",
                               iteration, attempt + 1, LOOP_LLM_RETRIES + 1, exc)
        assert last_exc is not None
        raise last_exc

    try:
        for i in range(1, max_iter + 1):
            state.metadata["agent_loop_iteration"] = i
            task_context = {
                "goal": goal,
                "user_query": state.user_query,
                "tool_history": _render_history(state),
                # ORCH/01：编排工具调用轨迹（make_plan/execute_plan/... 已调过哪些）。
                # 编排不进 tool_results，mock 脚本据此判断"下一档该挂哪个"。
                "orch_history": _render_orch_history(state),
                "iteration": f"{i}/{max_iter}",
                # ORCH/01：给 MockLLM 单循环脚本的决策输入（真实 LLM 也会看到，
                # 有助于它判断"是否已反思过 / 是否需要交付"）。
                "replan_count": int(getattr(state, "replan_count", 0) or 0),
                "max_replans": int(getattr(state, "max_replans", 2) or 2),
                "reflection_decision": _reflection_decision_value(state),
                "instruction": (
                    "根据历史工具结果，决定下一步：继续调用某个工具收集证据，"
                    f"或调用 {FINISH_TOOL} 交付最终报告。"
                ),
            }
            if settings.use_mock_llm:
                # MockLLM 报告模板需要 analysis/reflection dict 才能产出与旧流水线
                # 同源的 Markdown；真实 LLM 自己写报告，不需要这俩大字段占上下文。
                if state.analysis is not None:
                    try:
                        task_context["analysis"] = state.analysis.model_dump()
                    except Exception:
                        pass
                if state.reflection is not None:
                    try:
                        task_context["reflection"] = state.reflection.model_dump()
                    except Exception:
                        pass
            user = build_user_message(
                state.user_query, task_context,
                budget_tokens=settings.prompt_budget_tokens,
            )
            result = _decide(_SYSTEM, user, tools, iteration=i)
            calls = result.get("tool_calls") or []
            content = result.get("content") or ""

            if not calls:
                # 模型不再调工具：若有内容则视作报告，否则视为放弃
                if content.strip():
                    state.report = content
                    state.status = "REPORT"
                    state.metadata["agent_loop"] = {"iterations": i, "ended": "content"}
                    return state
                state.status = "FAILED"
                state.error = f"agent loop 第 {i} 轮模型既不调工具也无内容"
                state.metadata["agent_loop"] = {"iterations": i, "ended": "no_action"}
                return state

            # 每轮只执行第一个 tool_call（单循环语义：一步一决策）
            call = calls[0]
            name = call.get("name", "")
            args = call.get("arguments") or {}
            if not isinstance(args, dict):
                args = {}

            if name == FINISH_TOOL:
                state.report = str(args.get("report") or content or "")
                state.status = "REPORT"
                state.metadata["agent_loop"] = {"iterations": i, "ended": FINISH_TOOL}
                logger.info("agent loop 在第 %d 轮交付报告", i)
                return state

            if _is_orchestration(name):
                # ORCH/01：编排工具直接分派到 node 函数（原地改 state）
                _run_orchestration(name, state, on_step=_notify)
                _orch_calls = state.metadata.setdefault("agent_loop_orch_calls", [])
                _orch_calls.append(name)
                state.metadata["agent_loop_last_orch"] = name
                continue

            # 真实数据工具调用：走 execute_tool，全部护栏生效
            step_id = f"loop_s{i}"
            tr = execute_tool(step_id, name, args, session_id=state.session_id)
            state.tool_results.append(tr)
            state.current_step_index = i
            _notify()

        # 迭代耗尽：强制收尾（best-effort 报告）
        state.status = "FAILED"
        state.error = f"agent loop 达到最大迭代数（{max_iter}）未交付报告"
        state.metadata["agent_loop"] = {"iterations": max_iter, "ended": "max_iterations"}
        return state
    except Exception as exc:  # noqa: BLE001 — fail-open：循环故障交回现有流水线
        logger.warning("agent loop 异常（fail-open，回落现有流水线）: %s", exc)
        state.metadata["agent_loop_error"] = str(exc)[:300]
        return None
