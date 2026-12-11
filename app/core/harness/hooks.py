"""HOOK/01：agent 循环固定挂点回调系统（借鉴 learn-claude-code s04_hooks）。

Hooks 在 agent 循环的**固定挂点**运行回调：

    UserPromptSubmit → [LLM] → PreToolUse → Tool → PostToolUse → [loop] → Stop

借鉴点与本项目落地差异：
- Claude Code 的 hook 回调返回 ``{"decision": "block"|"deny"|..., "reason": ...}``；
  本仓库用等价的 ``HookOutcome(decision, reason)``。``PreToolUse`` 可 deny 一次工具
  调用（安全阀），其余挂点只观测（返回值被忽略）。
- **进程级注册表**：hook 是部署期安装的扩展点（审计/脱敏/告警），不是跨请
  求可变业务状态。注册表本身进程单例；回调收到的 ``payload`` 全部来自当次调用，
  回调内部不持有跨请求状态（与既有"纯函数优先、零跨请求状态"纪律一致）。

三条纪律：
- **fail-open**：业务类 hook（``blocking=False``）异常吞掉不打断主流程；只有
  ``PreToolUse`` 的 deny 决策能真正拦截工具（安全类，fail-closed 只作用于这一次调用）。
- **有界**：单事件最多 ``MAX_HOOKS_PER_EVENT`` 个 hook，超出忽略（防注册表被撑爆）。
- **零依赖**：不 import 领域模块，harness 层保持纯净。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

logger = logging.getLogger("da.harness.hooks")


class HookEvent(str, Enum):
    """agent 循环固定挂点。"""

    USER_PROMPT_SUBMIT = "UserPromptSubmit"  # 用户 query 进入循环前
    PRE_TOOL_USE = "PreToolUse"              # 工具调用前（可 deny）
    POST_TOOL_USE = "PostToolUse"            # 工具调用后（观测结果）
    ON_LARGE_OUTPUT = "OnLargeOutput"        # 大输出被截断时（观测，可改写截断策略）
    STOP = "Stop"                            # 循环终态


# 单事件 hook 上限：超出忽略，防注册表被无限注册撑爆
MAX_HOOKS_PER_EVENT = 32


class HookDecision(str, Enum):
    """hook 回调可返回的决策。"""

    ALLOW = "allow"    # 继续（默认）
    DENY = "deny"      # 仅 PreToolUse 有效：拦截本次工具调用


@dataclass
class HookOutcome:
    """hook 回调返回值。非 blocking hook 返回 None 视为 ALLOW。"""

    decision: HookDecision = HookDecision.ALLOW
    reason: str = ""


HookCallback = Callable[[dict[str, Any]], "HookOutcome | None"]

# 进程级注册表。部署期安装（审计/脱敏/告警），非跨请求业务状态。
_HOOKS: dict[HookEvent, list[HookCallback]] = defaultdict(list)


def register_hook(event: HookEvent | str, callback: HookCallback) -> None:
    """安装一个 hook 回调到指定挂点。超出上限忽略（有界）。"""
    ev = HookEvent(event) if not isinstance(event, HookEvent) else event
    if len(_HOOKS[ev]) >= MAX_HOOKS_PER_EVENT:
        logger.warning("hook 注册表已满（event=%s, max=%d），忽略新回调",
                       ev.value, MAX_HOOKS_PER_EVENT)
        return
    _HOOKS[ev].append(callback)


def unregister_all(event: HookEvent | str | None = None) -> None:
    """清空注册表（指定事件或全部）。仅供测试隔离用。"""
    if event is None:
        _HOOKS.clear()
    else:
        ev = HookEvent(event) if not isinstance(event, HookEvent) else event
        _HOOKS.pop(ev, None)


def registered(event: HookEvent | str) -> int:
    """当前某事件已注册的 hook 数（可观测）。"""
    ev = HookEvent(event) if not isinstance(event, HookEvent) else event
    return len(_HOOKS.get(ev, []))


def _emit(event: HookEvent, payload: dict[str, Any], *, blocking: bool) -> "HookOutcome | None":
    """触发一个事件的所有 hook。fail-open：业务类异常吞掉；返回首个 DENY（若有）。"""
    outcome: HookOutcome | None = None
    for cb in list(_HOOKS.get(event, [])):
        try:
            res = cb(payload)
        except Exception as exc:  # noqa: BLE001 — hook 故障不打断主流程
            logger.warning("hook %s 回调异常（fail-open）: %s", event.value, exc)
            continue
        if res is None:
            continue
        try:
            dec = HookDecision(getattr(res, "decision", HookDecision.ALLOW))
        except ValueError:
            dec = HookDecision.ALLOW
        if dec == HookDecision.DENY:
            outcome = HookOutcome(HookDecision.DENY,
                                  getattr(res, "reason", "") or "")
            if blocking:
                return outcome  # deny 立即生效（安全阀）
    return outcome


def emit_user_prompt_submit(user_query: str, session_id: str = "",
                            metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """触发 UserPromptSubmit。返回最终 payload（当前无 hook 可改写 query，仅观测）。

    注意：为保持"query 不被静默改写"的安全不变量，本挂点**不允许**修改 user_query；
    payload 只读透传，返回值仅供调用方记录 metadata。
    """
    payload = {"user_query": user_query, "session_id": session_id,
               "metadata": metadata or {}}
    _emit(HookEvent.USER_PROMPT_SUBMIT, payload, blocking=False)
    return payload


def emit_pre_tool_use(tool: str, params: dict[str, Any], session_id: str = "",
                      step_id: str = "") -> HookOutcome:
    """触发 PreToolUse。返回 DENY 表示拦截本次调用（fail-closed 只作用于这一次）。"""
    payload = {"tool": tool, "params": params, "session_id": session_id,
               "step_id": step_id}
    outcome = _emit(HookEvent.PRE_TOOL_USE, payload, blocking=True)
    return outcome or HookOutcome(HookDecision.ALLOW, "")


def emit_post_tool_use(tool: str, params: dict[str, Any], result: Any,
                       session_id: str = "", step_id: str = "") -> None:
    """触发 PostToolUse。纯观测，返回值忽略。"""
    payload = {"tool": tool, "params": params, "result": result,
               "session_id": session_id, "step_id": step_id}
    _emit(HookEvent.POST_TOOL_USE, payload, blocking=False)


def emit_on_large_output(tool: str, truncated: dict[str, Any], stats: dict[str, Any],
                         session_id: str = "", step_id: str = "") -> None:
    """触发 OnLargeOutput。某工具输出超阈值被截断时观测（审计/告警）。

    纯观测：返回值忽略，hook 不可改回已被截断的输出（截断是上下文预算的安全
    不变量，不允许业务 hook 反向放大）。payload 带 tool + 截断后 raw + 统计
    （哪些字段被截 / 各截掉多少），供 eval 与成本观测消费。
    """
    payload = {"tool": tool, "truncated": truncated, "stats": stats,
               "session_id": session_id, "step_id": step_id}
    _emit(HookEvent.ON_LARGE_OUTPUT, payload, blocking=False)


def emit_stop(status: str, session_id: str = "",
              metadata: dict[str, Any] | None = None) -> None:
    """触发 Stop。循环终态观测。"""
    payload = {"status": status, "session_id": session_id, "metadata": metadata or {}}
    _emit(HookEvent.STOP, payload, blocking=False)


@dataclass
class HookStats:
    """一次工具调用的 hook 观测统计（写入 metadata 供 eval 用）。"""

    pre_denied: bool = False
    pre_reason: str = ""
    post_emitted: bool = False


def wrap_tool_call(tool: str, params: dict[str, Any], session_id: str,
                   step_id: str, invoke: Callable[[], Any]) -> "tuple[Any, HookStats]":
    """包裹一次工具调用：PreToolUse → invoke → PostToolUse。

    deny 时**不调用** ``invoke``，返回一个 FAILED 形状的 dict + ``pre_denied=True``。
    invoke 抛异常照常上抛（由调用方既有重试/审计逻辑处理）；本函数只负责挂点。
    """
    stats = HookStats()
    pre = emit_pre_tool_use(tool, params, session_id, step_id)
    if pre.decision == HookDecision.DENY:
        stats.pre_denied = True
        stats.pre_reason = pre.reason
        blocked = {"ok": False, "error": f"hook denied: {pre.reason}",
                   "hook_denied": True}
        # deny 也走 PostToolUse，让审计 hook 看见被拦的调用
        emit_post_tool_use(tool, params, blocked, session_id, step_id)
        return blocked, stats
    result = invoke()
    stats.post_emitted = True
    emit_post_tool_use(tool, params, result, session_id, step_id)
    return result, stats
