"""MULTI-AGENT/01：how-agentic 能力 cap.how-agentic.multi-agent-collaboration。

多智能体协作架构：委派式/交接式/团队式三种组织形式、Handoff 状态机、
任务依赖图调度器、检查与修订循环、协作代价分析。

本模块叠加在 DAA 现有 supervisor.py（委派式并行子分析）与 handoff.py
（五段结构交接 note）之上，作为可选能力层：
- 委派式协作三层：单任务委派 / 并行委派（共同背景同步） / 分层委派；
- Handoff 状态机：原子更新 session.active_member + session.context，
  交接只在聊天里说但不更新 active_member 的情况形同虚设；
- 任务依赖图调度器：只认“验收通过”的前置，原子任务领取（检查可领 +
  登记负责人合并为一步）；
- 检查与修订循环：硬上限 + 达标退出，耗尽返回 incomplete 并保留证据。

设计约束：
- 增量不破坏：supervisor.run_supervisor / handoff.build_handoff_note 全部保留；
  本层叠加协作编排器，现网行为 100% 不变。
- fail-open：任何协作层异常都不 500，回落单智能体 pipeline。
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

logger = logging.getLogger("da.multiagent.collaboration")


# --------------------------------------------------------------------------- #
# 三种组织形式
# --------------------------------------------------------------------------- #
class OrgForm(str, Enum):
    DELEGATION = "delegation"   # 主智能体保留整体责任，派出子智能体后交回结果
    HANDOFF = "handoff"         # 控制权转移给接手成员
    TEAM = "team"               # 多名成员围绕共同目标持续合作


# --------------------------------------------------------------------------- #
# 委派式协作：三要素 goal + context + output
# --------------------------------------------------------------------------- #
@dataclass
class Delegation:
    """单次委派请求：三要素缺一不可。"""

    delegation_id: str
    goal: str               # 目标
    context: dict[str, Any]  # 背景（并行委派时必须同步共同背景）
    output: dict[str, Any]   # 交付物约定
    assignee: str = ""      # 子智能体/成员身份
    status: str = "pending"  # pending / done / rejected / incomplete
    report: Optional[dict[str, Any]] = None
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "delegation_id": self.delegation_id,
            "goal": self.goal,
            "context": self.context,
            "output": self.output,
            "assignee": self.assignee,
            "status": self.status,
            "report": self.report,
            "evidence": self.evidence,
        }


class DelegationManager:
    """委派式协作调度器（multi-agent-collaboration §I.1）。

    委派请求必须包含三要素：goal + context + output。并行委派时，共同背景
    必须同步——只给各自局部故事会让成员加入与全局无关的道具/设定，破坏
    全局一致性（CE-021）。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.delegations: dict[str, Delegation] = {}
        self.shared_story: dict[str, Any] = {}  # 并行委派的共同背景

    def confirm_shared_story(self, story: dict[str, Any]) -> None:
        """对齐共同背景（并行委派前必须调用）。"""
        with self._lock:
            self.shared_story = dict(story)

    def delegate(self, goal: str, context: dict[str, Any],
                 output: dict[str, Any], assignee: str = "") -> Delegation:
        """创建委派（三要素齐全才入表）。"""
        if not goal or not output:
            raise ValueError("委派缺少三要素：goal/context/output")
        full_context = dict(context)
        full_context["_shared_story"] = dict(self.shared_story)
        d = Delegation(
            delegation_id=f"deleg_{uuid.uuid4().hex[:8]}",
            goal=goal,
            context=full_context,
            output=output,
            assignee=assignee,
        )
        with self._lock:
            self.delegations[d.delegation_id] = d
        return d

    def parallel_delegate(self, items: list[dict[str, Any]],
                          shared_story: dict[str, Any]) -> list[Delegation]:
        """并行委派：先确认共同背景，再同时 spawn 多个子任务。"""
        self.confirm_shared_story(shared_story)
        return [self.delegate(
            goal=it["goal"],
            context=it.get("context", {}),
            output=it.get("output", {}),
            assignee=it.get("assignee", ""),
        ) for it in items]

    def accept_result(self, delegation_id: str,
                      report: dict[str, Any],
                      has_supporting_evidence: bool) -> bool:
        """子智能体返回 report，主智能体核对 has_supporting_evidence 后决定采用。

        任务完成以验收通过为准，非提交（提交≠覆盖全部必查项）。
        """
        with self._lock:
            d = self.delegations.get(delegation_id)
            if d is None:
                return False
            if not has_supporting_evidence:
                d.status = "rejected"
                return False
            d.report = report
            d.evidence = report.get("evidence", [])
            d.status = "done"
            return True

    def get_done(self) -> list[Delegation]:
        with self._lock:
            return [d for d in self.delegations.values() if d.status == "done"]


# --------------------------------------------------------------------------- #
# Handoff 状态机（multi-agent-collaboration §I.2）
# --------------------------------------------------------------------------- #
class HandoffState(str, Enum):
    IDLE = "idle"
    PREPARING = "preparing"
    TRANSFERRED = "transferred"
    COMPLETED = "completed"


@dataclass
class SessionRoute:
    """会话路由状态：交接只在聊天里说但不更新 active_member，下一条追问
    依然落回原成员，交接形同虚设（CE-023）。必须原子更新 active_member
    与 context。"""

    session_id: str
    active_member: str
    context: dict[str, Any] = field(default_factory=dict)
    state: HandoffState = HandoffState.IDLE
    history: list[dict[str, Any]] = field(default_factory=list)


class HandoffMachine:
    """Handoff 状态机：控制权转移给接手成员，后续用户输入直接路由到
    接手者会话。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, SessionRoute] = {}

    def get_route(self, session_id: str) -> SessionRoute:
        with self._lock:
            return self._sessions.get(session_id) or SessionRoute(
                session_id=session_id, active_member="primary")

    def handoff(self, session_id: str, target_member: str,
                context: dict[str, Any]) -> bool:
        """原子更新路由字段：active_member + context 一并切换，后续 run()
        都以 active_member 为路由目标。"""
        with self._lock:
            route = self._sessions.get(session_id)
            if route is None:
                route = SessionRoute(session_id=session_id,
                                     active_member="primary")
                self._sessions[session_id] = route
            # 验证目标与上下文
            if not target_member or not context:
                return False
            route.active_member = target_member
            route.context = dict(context)
            route.state = HandoffState.TRANSFERRED
            route.history.append({
                "ts": time.time(),
                "from": route.active_member,
                "to": target_member,
                "action": "handoff",
            })
            return True

    def route_to(self, session_id: str) -> str:
        """返回当前应路由的成员。"""
        with self._lock:
            route = self._sessions.get(session_id)
            return route.active_member if route else "primary"

    def complete(self, session_id: str) -> None:
        with self._lock:
            route = self._sessions.get(session_id)
            if route:
                route.state = HandoffState.COMPLETED


# --------------------------------------------------------------------------- #
# 任务依赖图调度器（multi-agent-collaboration §I.3）
# --------------------------------------------------------------------------- #
@dataclass
class TaskNode:
    task_id: str
    title: str
    dependencies: list[str] = field(default_factory=list)
    status: str = "pending"   # pending / claimed / accepted / blocked / failed
    owner: Optional[str] = None
    context: dict[str, Any] = field(default_factory=dict)
    result: Optional[dict[str, Any]] = None


class DependencyGraphScheduler:
    """任务依赖图调度器：只认验证通过的前置，不认仅返回的。

    原子任务领取：把“检查任务是否可领”与“登记负责人”合并为一步不可中断
    操作，防止并发重复领取（CE-037 风格）。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.tasks: dict[str, TaskNode] = {}
        self.accepted: set[str] = set()  # 验证通过的 task_id

    def add_task(self, task: TaskNode) -> None:
        with self._lock:
            self.tasks[task.task_id] = task

    def claim_atomically(self, task_id: str, worker: str) -> bool:
        """检查可领 + 登记负责人合并为一步，防止并发重复领取。"""
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                return False
            if task.status != "pending":
                return False
            # 前置必须全部验证通过
            for dep in task.dependencies:
                if dep not in self.accepted:
                    return False
            task.status = "claimed"
            task.owner = worker
            return True

    def accept(self, task_id: str, result: dict[str, Any]) -> None:
        """前置任务验证通过后才放行下游依赖任务。"""
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                return
            task.status = "accepted"
            task.result = result
            self.accepted.add(task_id)

    def ready_tasks(self) -> list[TaskNode]:
        """所有依赖已验证通过且尚未执行的任务。"""
        with self._lock:
            ready = []
            for t in self.tasks.values():
                if t.status != "pending":
                    continue
                if all(dep in self.accepted for dep in t.dependencies):
                    ready.append(t)
            return ready

    def blocked_reasons(self) -> list[str]:
        with self._lock:
            out = []
            for t in self.tasks.values():
                if t.status == "pending":
                    missing = [d for d in t.dependencies if d not in self.accepted]
                    if missing:
                        out.append(f"{t.task_id}: 等待 {missing}")
            return out

    def schedule(self, workers: int,
                 dispatch: Callable[[TaskNode, str], Any]) -> dict[str, Any]:
        """按依赖图调度：只派发依赖已验证通过的任务，原子领取。"""
        results: dict[str, Any] = {}
        with self._lock:
            ready = self.ready_tasks()
            slots = min(workers, len(ready))
            for task in ready[:slots]:
                if self.claim_atomically(task.task_id, f"worker_{uuid.uuid4().hex[:4]}"):
                    try:
                        res = dispatch(task, task.owner or "")
                        results[task.task_id] = res
                    except Exception as exc:  # noqa: BLE001 — fail-open
                        logger.warning("任务 %s 调度失败：%s", task.task_id, exc)
                        results[task.task_id] = {"ok": False, "error": str(exc)}
        return results


# --------------------------------------------------------------------------- #
# 检查与修订循环（multi-agent-collaboration §I.4）
# --------------------------------------------------------------------------- #
@dataclass
class RevisionResult:
    candidate: Any
    evidence: Any
    attempts: int
    final_decision: str   # "passed" / "incomplete"


class RevisionLoop:
    """检查与修订循环：必须有硬上限 + 达标退出。

    每次迭代都重新检查当前候选，旧版本检查结果不沿用。达标即刻交付；
    耗尽返回 incomplete 并保留证据。
    """

    def __init__(self, revision_budget: int = 3) -> None:
        self.revision_budget = revision_budget

    def run(self, task: Any, maker: Any, reviewer: Any) -> RevisionResult:
        candidate = maker.run(task)
        for attempt in range(self.revision_budget + 1):
            # 重新检查当前候选（旧版本检查结果不沿用）
            evidence = reviewer.inspect(candidate, task.requirements if hasattr(task, "requirements") else {})
            if getattr(evidence, "meets_requirements", False):
                return RevisionResult(candidate, evidence, attempt, "passed")
            if attempt == self.revision_budget:
                return RevisionResult(candidate, evidence, attempt + 1, "incomplete")
            feedback = reviewer.explain(getattr(candidate, "version", attempt), evidence)
            candidate = maker.revise(candidate, feedback)
        return RevisionResult(candidate, None, self.revision_budget + 1, "incomplete")


# --------------------------------------------------------------------------- #
# 协作代价分析（multi-agent-collaboration §R）
# --------------------------------------------------------------------------- #
def collaboration_cost(
    s_full: float, s_split: float, s_team: float
) -> dict[str, float]:
    """协作代价可拆解：

    S_full（完整信息单体）− S_split（分块信息单体）= 材料分散代价；
    S_split − S_team（分散团队）= 跨成员沟通代价。

    这是理论参照公式，不是可精确测量的指标。
    """
    material_dispersion = s_full - s_split
    cross_member_comm = s_split - s_team
    return {
        "material_dispersion_cost": round(material_dispersion, 4),
        "cross_member_communication_cost": round(cross_member_comm, 4),
        "note": "理论参照公式，非精确测量指标",
    }


__all__ = [
    "OrgForm",
    "Delegation",
    "DelegationManager",
    "HandoffMachine",
    "SessionRoute",
    "TaskNode",
    "DependencyGraphScheduler",
    "RevisionLoop",
    "RevisionResult",
    "collaboration_cost",
]
