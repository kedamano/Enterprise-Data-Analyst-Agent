"""HARNESS API：把通用 harness 能力（s02/s04/s08/s17/s06）暴露成可触发端点。

目的：让前端与 eval 能**真正驱动**这批能力，而不是只在 graph 内部静默生效：
- ``GET  /harness/tools``      —— 工具注册表（TOOLREG/01）可观测：spec + 可规划性 + 绑定态
- ``GET  /harness/hooks``      —— Hook 挂点（HOOK/01）可观测：各事件已注册回调数
- ``POST /harness/goal-judge`` —— 独立 Goal 判官（GOALJUDGE/01）单点触发：给目标+findings，
                                  返回结构化 verdict（不依赖完整 pipeline）
- ``POST /harness/subagents/run``    —— 单个子 agent（SUBAGENT/01）委托
- ``POST /harness/subagents/delegate`` —— 批量委托多个子 agent（并行视角的第二意见）

设计约束：
- **如实反映开关**：``goal_judge`` / ``subagent`` 受各自 enabled 开关约束，关闭时返回
  ``{"ok": False, "error": "...disabled"}`` 并附 ``switch`` 字段——这是"没接"而非"查过没结果"，
  与"零 claim ≠ 零幻觉"同一条纪律。
- **不新增鉴权面**：走全局 auth 中间件（与 experts/debug 一致）。
- **fail-open**：单点触发异常返回 ``ok=False``，绝不 500。
- **context compression（CTX-ACT/01）不暴露执行端点**：它是 graph 内 reflection 后自动
  触发的内部动作，不是外部可调用单元；强行暴露会造成"看似可单独跑、实则无 state 上下文"
  的误导。它的可见性走 run metadata（``metadata["context_compression"]``）。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ...config import get_settings
from ...core.agents.data_analyst.state import AgentState

router = APIRouter(prefix="/harness", tags=["harness"])


# --------------------------------------------------------------------------- #
# 读取类：工具注册表 / hooks 可观测
# --------------------------------------------------------------------------- #
@router.get("/tools")
def list_tools() -> dict[str, Any]:
    """工具注册表快照：spec 名单 + 可规划性 + 实现绑定态。"""
    from ...core.harness.tool_registry import TOOL_SPECS, _BINDINGS
    from ...core.tools import REGISTRY

    items = []
    for name, spec in TOOL_SPECS.items():
        items.append({
            "name": name,
            "description": getattr(spec, "description", ""),
            "permission": getattr(getattr(spec, "permission", None), "value",
                                  getattr(spec, "permission", None)),
            "plannable": name not in _not_plannable(),
            "bound": name in _BINDINGS or name in REGISTRY,
        })
    items.sort(key=lambda x: x["name"])
    return {"tools": items, "total": len(items)}


def _not_plannable() -> frozenset[str]:
    from ...core.tools import specs as sp
    return sp.NOT_PLANNABLE_TOOLS


@router.get("/hooks")
def list_hooks() -> dict[str, Any]:
    """Hook 挂点快照：每个事件已注册的回调数（可观测，不含回调实现）。"""
    from ...core.harness.hooks import HookEvent, registered

    events = {}
    for ev in HookEvent:
        events[ev.value] = registered(ev)
    return {
        "events": events,
        "note": "hook 是部署期安装的扩展点（审计/脱敏/告警）；此处只暴露计数，"
                "不暴露回调实现（安全边界）",
    }


# --------------------------------------------------------------------------- #
# Goal 判官（s17）单点触发
# --------------------------------------------------------------------------- #
class GoalJudgeRequest(BaseModel):
    """独立 Goal 判官输入：目标 + 精简证据（不传整包 state）。"""

    goal: str = ""
    user_query: str = ""
    findings: list[str] = Field(default_factory=list)
    replan_count: int = 0


@router.post("/goal-judge")
def goal_judge_endpoint(req: GoalJudgeRequest) -> dict[str, Any]:
    """单点触发独立判官：返回结构化 verdict，供前端/eval 复核"目标是否真达成"。"""
    from ...core.agents.data_analyst.goal_judge import judge_goal

    settings = get_settings()
    enabled = bool(getattr(settings, "goal_judge_enabled", False))
    if not enabled:
        return {"ok": False, "error": "goal_judge_enabled=False", "switch": "goal_judge_enabled"}
    if settings.use_mock_llm:
        return {"ok": False, "error": "mock llm", "switch": "use_mock_llm"}
    if not (req.goal.strip() or req.user_query.strip()):
        return {"ok": False, "error": "goal 与 user_query 不能同时为空"}

    # 构造最小 state（judge_goal 只读 goal/user_query/analysis.findings/tool_results/replan_count）
    state = AgentState(
        user_query=req.user_query,
        plan={"goal": req.goal},
        analysis={"findings": [{"finding": f} for f in req.findings]},
        replan_count=req.replan_count,
    )
    try:
        verdict = judge_goal(state)
    except Exception as exc:  # noqa: BLE001 — fail-open
        return {"ok": False, "error": str(exc)[:300]}
    if verdict is None:
        # judge_goal 返回 None：开关刚变 / mock / goal 为空 / 调用故障（fail-open）
        return {"ok": False, "error": "判官跳过或故障（fail-open）",
                "switch": "goal_judge_enabled"}
    return {"ok": True, "verdict": verdict.model_dump()}


# --------------------------------------------------------------------------- #
# 子 agent（s06）委托
# --------------------------------------------------------------------------- #
class SubagentTask(BaseModel):
    """单个子 agent 委托任务。"""

    name: str = "subagent"
    task_brief: str
    evidence: list[Any] = Field(default_factory=list)
    persona: str = ""
    tier: Optional[str] = None


class SubagentRunRequest(SubagentTask):
    pass


class SubagentDelegateRequest(BaseModel):
    tasks: list[SubagentTask] = Field(..., min_length=1, max_length=8)


def _run_one(task: SubagentTask) -> dict[str, Any]:
    from ...core.agents.data_analyst.subagent import run_subagent

    out = run_subagent(
        task.task_brief,
        evidence=task.evidence or None,
        persona=task.persona,
        tier=task.tier,
    )
    out["name"] = task.name
    return out


@router.post("/subagents/run")
def subagent_run(req: SubagentRunRequest) -> dict[str, Any]:
    """运行单个独立上下文子 agent，返回结构化结论。"""
    settings = get_settings()
    if not getattr(settings, "subagent_delegation_enabled", False):
        return {"ok": False, "error": "subagent_delegation_enabled=False",
                "switch": "subagent_delegation_enabled"}
    if settings.use_mock_llm:
        return {"ok": False, "error": "mock llm", "switch": "use_mock_llm"}
    try:
        return _run_one(req)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:300]}


@router.post("/subagents/delegate")
def subagent_delegate(req: SubagentDelegateRequest) -> dict[str, Any]:
    """批量委托多个子 agent（各自独立上下文），返回每个的结构化结论。"""
    settings = get_settings()
    if not getattr(settings, "subagent_delegation_enabled", False):
        return {"ok": False, "error": "subagent_delegation_enabled=False",
                "switch": "subagent_delegation_enabled"}
    if settings.use_mock_llm:
        return {"ok": False, "error": "mock llm", "switch": "use_mock_llm"}
    results = []
    for task in req.tasks:
        try:
            results.append(_run_one(task))
        except Exception as exc:  # noqa: BLE001 — 单个失败不打断其余
            results.append({"ok": False, "name": task.name, "error": str(exc)[:300]})
    return {"ok": True, "results": results, "total": len(results)}
