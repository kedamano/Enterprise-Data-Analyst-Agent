"""ASYNC/01：长任务异步化。

把耗时的 ``run_analysis`` 放进后台线程，API 立即返回 ``202 + task_id``，
客户端轮询 ``GET /chat/analyze/task/{id}`` 取结果，或订阅 SSE 流。

设计约束：
- **有界 + TTL**：任务表最多 ``async_analysis_max_tasks`` 条，结果保留
  ``async_analysis_task_ttl_s`` 秒，超时/超量自动回收（防内存泄漏）。
- **进程内**：单实例部署够用；多副本需换 Redis/DB 队列（此处不引入外部依赖）。
- **fail-safe**：后台异常被捕获并落到任务表，绝不静默丢失。
- **结果持久化**：完成后 ``checkpoint.save(state)``，结果可从 checkpoint 重建。
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Optional

from ...config import get_settings

logger = logging.getLogger(__name__)

_executor: Optional[ThreadPoolExecutor] = None
_executor_lock = threading.Lock()
_tasks: dict[str, "AsyncTask"] = {}
_tasks_lock = threading.Lock()


@dataclass
class AsyncTask:
    task_id: str
    session_id: str
    status: str = "pending"          # pending | running | done | failed
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    result: Any = None               # AgentState（done 时）
    error: Optional[str] = None
    # ASYNC/02：进度可观测 + 协作式取消。progress 在每个 pipeline 节点完成后更新，
    # 让前端能画"已完成 3/5 个维度分析"这类进度条，而不是只能轮询一个 status 字。
    progress: float = 0.0            # 0.0 ~ 1.0
    stage: str = ""                  # 最近完成的节点：context / planner / executor / ...
    message: str = ""                # 人类可读进度描述
    # 协作式取消：只在节点边界检查（不打断正在跑的单节点），安全。
    cancel_event: threading.Event = field(default_factory=threading.Event)


_STAGE_PROGRESS = {
    "INIT": (0.05, "init"),
    "UNDERSTAND": (0.15, "context"),
    "PLAN": (0.35, "planner"),
    "EXECUTE": (0.6, "executor"),
    "ANALYZE": (0.8, "analyst"),
    "REFLECT": (0.9, "reflection"),
    "REPORT": (0.95, "reporter"),
    "FINISH": (1.0, "done"),
}
_STAGE_LABELS_ZH = {
    "context": "理解问题与上下文",
    "planner": "生成分析计划",
    "executor": "执行工具查询",
    "analyst": "多维度数据分析",
    "reflection": "结果校验与反思",
    "reporter": "生成最终报告",
}


def _executor_progress(state):
    """EXECUTE 阶段按计划步骤完成数细化进度，避免长时间停在 0.6。

    真实结构：state.plan.steps 是 PlanStep 列表，已完成数看
    state.tool_results（ToolResult，含 step_id）。任一不存在则不细化。
    """
    plan = getattr(state, "plan", None)
    steps = getattr(plan, "steps", None) if plan is not None else None
    if not steps:
        return None
    total = len(steps)
    results = getattr(state, "tool_results", None) or []
    done_ids = {r.step_id for r in results if getattr(r, "step_id", None)}
    done = sum(1 for s in steps if getattr(s, "id", None) in done_ids)
    frac = 0.45 + 0.25 * (done / total)
    return (round(frac, 3), "executor %d/%d" % (done, total))


def _update_progress_locked(task, state):
    """根据一帧 AgentState 快照推进度/阶段/描述（须在 _tasks_lock 下调用）。"""
    status = getattr(state, "status", "") or ""
    computed = _executor_progress(state) if status == "EXECUTE" else _STAGE_PROGRESS.get(status)
    if computed is None:
        return
    frac, label = computed
    if frac < task.progress:
        return
    task.progress = frac
    if status == "EXECUTE":
        task.stage = "executor"
        task.message = label
    else:
        task.stage = label
        task.message = _STAGE_LABELS_ZH.get(label, label)


def cancel(task_id):
    """协作式取消：置位标志，_run 在下一个节点边界停止。"""
    with _tasks_lock:
        task = _tasks.get(task_id)
        if task is None:
            return False
        if task.status in ("pending", "running"):
            task.cancel_event.set()
        return True


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="async-analysis")
        return _executor


def _reap_locked() -> None:
    """在持锁状态下回收过期 / 超量任务（FIFO）。"""
    settings = get_settings()
    ttl = settings.async_analysis_task_ttl_s
    now = time.time()
    # 1) TTL：已结束且超龄的移除
    for tid in [t for t, v in _tasks.items()
                if v.finished_at is not None and now - v.finished_at > ttl]:
        _tasks.pop(tid, None)
    # 2) 容量：超量时按创建时间从旧到新移除已结束的
    max_tasks = settings.async_analysis_max_tasks
    if len(_tasks) > max_tasks:
        finished = sorted(
            (v for v in _tasks.values() if v.finished_at is not None),
            key=lambda v: v.created_at,
        )
        for v in finished:
            if len(_tasks) <= max_tasks:
                break
            _tasks.pop(v.task_id, None)


def submit(session_id: str, query: str, history, *, force_full_rerun: bool = False,
           skill_ids=None, expert_ids=None, plan_override=None) -> str:
    """提交一个异步分析任务，立即返回 task_id。"""
    from ...core.agents.data_analyst.graph import run_analysis

    task_id = uuid.uuid4().hex
    task = AsyncTask(task_id=task_id, session_id=session_id)
    with _tasks_lock:
        _reap_locked()
        _tasks[task_id] = task

    def _run() -> None:
        with _tasks_lock:
            task.status = "running"
        try:
            # ASYNC/02：走流式路径，每个节点完成即更新 task.progress / stage / message，
            # 让轮询方能看到"进行到哪一步"，而不是只能盯着一个 status 字。同时每帧
            # 检查协作式取消标志——只在节点边界取消，不打断正在跑的单节点（安全）。
            from ...core.agents.data_analyst.graph import stream_analysis

            state = None
            for state in stream_analysis(session_id, query, history,
                                         force_full_rerun=force_full_rerun,
                                         skill_ids=skill_ids, expert_ids=expert_ids,
                                         plan_override=plan_override):
                if task.cancel_event.is_set():
                    with _tasks_lock:
                        task.status = "cancelled"
                        task.message = "cancelled at node boundary"
                        task.finished_at = time.time()
                    logger.info("async task %s cancelled", task_id)
                    return
                _update_progress_locked(task, state)
            with _tasks_lock:
                task.result = state
                task.status = "done"
                task.progress = 1.0
                task.finished_at = time.time()
            # 结果落 checkpoint，供轮询方按需重建
            try:
                from ...core.agents.data_analyst import checkpoint
                checkpoint.save(state)
            except Exception as exc:  # noqa: BLE001
                logger.warning("async 任务 %s checkpoint 保存失败: %s", task_id, exc)
        except Exception as exc:  # noqa: BLE001 — 后台异常必须落表，不能丢
            logger.exception("async 任务 %s 执行失败", task_id)
            with _tasks_lock:
                task.status = "failed"
                task.error = str(exc)[:500]
                task.finished_at = time.time()

    _get_executor().submit(_run)
    return task_id


def get(task_id: str) -> Optional[AsyncTask]:
    with _tasks_lock:
        _reap_locked()
        return _tasks.get(task_id)


def snapshot(task_id: str) -> Optional[dict[str, Any]]:
    """返回可 JSON 序列化的任务快照（不含完整 AgentState）。"""
    t = get(task_id)
    if t is None:
        return None
    return {
        "task_id": t.task_id,
        "session_id": t.session_id,
        "status": t.status,
        "created_at": t.created_at,
        "finished_at": t.finished_at,
        "error": t.error,
        # ASYNC/02：进度三件套，前端轮询即可画进度条 + 阶段文案
        "progress": t.progress,
        "stage": t.stage,
        "message": t.message,
    }
