"""TOOL/01：Planner 的原生 function-calling 路径（opt-in）。

把可用工具的 ``input_schema`` 转成 OpenAI 协议层 ``tools=[...]``，
调用 ``complete_with_tools``，把模型返回的 ``tool_calls`` 映射成 ``PlanStep``。

**为什么需要它**：自研 JSON 计划器 + 波次调度是"应用层"编排，换更强的
支持原生并行工具调用的模型时无法利用其协议层能力。此路径让模型直接
产出结构化 tool_calls，绕开 JSON-mode 的解析脆弱性。

**fail-safe**：任何一步失败都返回 None，由 run_planner 回退到现有 JSON
计划器 —— native 路径只是**增强**，不是替换。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from ....config import get_settings
from ....infrastructure.llm.router import get_llm
from ...prompts import build_system_message, build_user_message
from ..data_analyst.state import PlanModel, PlanStep

logger = logging.getLogger(__name__)


def _openai_tools(tool_names: list[str]) -> list[dict[str, Any]]:
    """把 TOOL_SPECS 里被选中的工具转成 OpenAI ``tools`` schema。"""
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
    return out


def _tool_calls_to_plan(calls: list[dict[str, Any]], goal: str) -> PlanModel:
    """把模型返回的 tool_calls 序列映射成 PlanModel（线性步骤，按序依赖）。"""
    steps: list[PlanStep] = []
    prev_id: Optional[str] = None
    for i, c in enumerate(calls, start=1):
        name = c.get("name", "")
        args = c.get("arguments") or {}
        sid = f"s{i}"
        steps.append(PlanStep(
            id=sid,
            objective=f"调用 {name}",
            action=name,
            tool=name,
            dependencies=[prev_id] if prev_id else [],
            input=args if isinstance(args, dict) else {},
        ))
        prev_id = sid
    return PlanModel(goal=goal or "native tool calling plan", steps=steps)


def try_native_plan(state, task_context: dict[str, Any]) -> Optional[PlanModel]:
    """尝试用原生 function-calling 产出计划；不可用 / 失败返回 None。

    仅在 ``native_tool_calling_enabled=True`` 且非 Mock 时尝试。
    """
    settings = get_settings()
    if not getattr(settings, "native_tool_calling_enabled", False):
        return None
    if settings.use_mock_llm:
        return None

    tool_names = task_context.get("available_tools")
    if not tool_names:
        # 没有路由结果时用全量内置工具（小集合）
        from ....core.tools.specs import TOOL_SPECS
        tool_names = list(TOOL_SPECS)
    tools = _openai_tools(list(tool_names))
    if not tools:
        return None

    try:
        llm = get_llm()
        if not hasattr(llm, "complete_with_tools"):
            return None
        system = build_system_message("planner", with_persona=None)
        user = build_user_message(
            state.user_query,
            task_context,
            budget_tokens=settings.prompt_budget_tokens,
        )
        result = llm.complete_with_tools(
            system, user, tools, tool_choice="auto", stage="planner",
        )
        calls = result.get("tool_calls") or []
        if not calls:
            # 模型选择不调工具（或离线 mock）：回退 JSON 计划器
            logger.info("native planner 返回空 tool_calls，回退 JSON 计划器")
            return None
        plan = _tool_calls_to_plan(calls, goal=state.context.objective if state.context else "")
        state.metadata["native_tool_calling"] = {"steps": len(plan.steps)}
        logger.info("native planner 产出 %d 步（协议层 tool_calls）", len(plan.steps))
        return plan
    except NotImplementedError:
        logger.info("当前 LLM 不支持 native tool calling，回退 JSON 计划器")
        return None
    except Exception as exc:  # noqa: BLE001 — fail-open 是设计目标
        logger.warning("native planner 失败，回退 JSON 计划器: %s", exc)
        state.metadata["native_tool_calling_error"] = str(exc)[:200]
        return None
