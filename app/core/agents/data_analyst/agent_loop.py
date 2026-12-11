"""AGENTLOOP/01：模型驱动的单循环执行器（borrowed from learn-claude-code s01_agent_loop）。

断在哪：现有六节点流水线由**代码写死**编排（planner→executor→analyst→reflection→reporter），
模型只在每个节点内部做局部决策，节点之间的调度路径是固定的。s01 的 insight 是：
**让模型自己拿方向盘** —— 单循环 ``while: LLM 决定调哪个工具 → 执行 → 观察结果 → 喂回``，
模型每步自主决定"下一步调什么 / 传什么参数 / 何时结束"。

本模块提供一个**可选执行器**（``run_agent_loop``）：仅在 ``agent_loop_enabled=True`` 且非
mock 时启用；否则 graph 走现有流水线（零影响）。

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

# 交付工具（模型用它显式结束循环并给出报告）。不进 TOOL_SPECS —— 它是循环控制信号，
# 不是真实数据工具（不执行任何计算）。
FINISH_TOOL = "submit_report"

# 循环内 LLM 调用的有界重试（网络抖动/限流时不立刻放弃模型方向盘）。
LOOP_LLM_RETRIES = 2

_SYSTEM = (
    "你是数据分析 agent，拥有以下工具。请自主决定每一步调用哪个工具、传什么参数，"
    "以回答用户问题。每轮只能调用一个工具。收集到足够证据后，调用 "
    f"{FINISH_TOOL} 工具交付最终报告（report 字段写完整的中文 Markdown 报告，"
    "含结论、关键数字及其来源步骤、口径与缺口披露）。不要凭空编造数字。"
)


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
    """把工具 spec 转成协议层 ``tools=[...]``；末尾追加 submit_report 结束信号。"""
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


def run_agent_loop(
    state: AgentState,
    on_step: Optional[Callable[[AgentState], None]] = None,
) -> Optional[AgentState]:
    """模型驱动的单循环执行器。返回更新后的 state；不可用/关闭返回 None（graph 回落）。

    ``on_step``：每执行完一个真实工具后回调（传入当前 state），供流式路径逐帧
    yield 进度快照——前端据此"执行一条、显示一条"动态下翻，而非只在头尾各拿一帧。
    回调异常不阻断循环（fail-open）。
    """
    settings = get_settings()
    if not getattr(settings, "agent_loop_enabled", False):
        return None
    if settings.use_mock_llm:
        # mock 模式无协议层 tool_calls，单循环无法驱动；交回现有流水线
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
    goal = (getattr(state.context, "objective", "") if state.context else "") \
        or state.user_query

    def _notify() -> None:
        if on_step is None:
            return
        try:
            on_step(state)
        except Exception as exc:  # noqa: BLE001 — 逐帧回调故障不影响循环
            logger.debug("agent loop on_step 回调异常（忽略）: %s", exc)

    def _decide(system: str, user: str, tools: list[dict[str, Any]]) -> dict[str, Any]:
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
                               i, attempt + 1, LOOP_LLM_RETRIES + 1, exc)
        assert last_exc is not None
        raise last_exc

    try:
        for i in range(1, max_iter + 1):
            state.metadata["agent_loop_iteration"] = i
            task_context = {
                "goal": goal,
                "user_query": state.user_query,
                "tool_history": _render_history(state),
                "iteration": f"{i}/{max_iter}",
                "instruction": (
                    "根据历史工具结果，决定下一步：继续调用某个工具收集证据，"
                    f"或调用 {FINISH_TOOL} 交付最终报告。"
                ),
            }
            user = build_user_message(
                state.user_query, task_context,
                budget_tokens=settings.prompt_budget_tokens,
            )
            result = _decide(_SYSTEM, user, tools)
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

            # 真实工具调用：走 execute_tool，全部护栏生效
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
