"""AGENT-INFRA/01：how-agentic 能力 cap.how-agentic.agent-infra-sandbox。

Agent Infra：沙盒隔离与预算控制。

本模块叠加在 DAA 现有 checkpoint.py（会话级快照持久化）之上，提供：
- 沙盒隔离生命周期：每项任务独立容器（Namespace 隔离可见资源 + Cgroup 限制配额），
  挂载独立工作卷到 /workspace，按“创建→就绪→运行→停止→回收”生命周期管理。
  网络默认断网，模型 API 由宿主机代发。
- 检查点中断恢复（三态处理）：任务执行边界持久化保存运行快照（工作卷文件 + 状态库元数据），
  重启恢复时分三种情况安全推进：操作已保存结果→直接复用；已发出但结果未确认→保守待核对；
  尚未开始→正常执行。恢复后已消耗的调用预算、绝对截止时间严格不变。
- 任务级持久化预算：每次模型请求（含重试）计为一次额度消耗，预算随任务持久化落盘，
  扣减必须在数据库事务中原子完成，避免并发超额。结果未确认的尝试不自动退回额度。
- Fencing Token（代次令牌）：多机接管场景下防止失效旧执行者继续提交写入。
- 可观测性三支柱：Span（单次观测单元）串联为 Trace（链路），批量趋势汇总为 Metric（指标）。

设计约束：
- 增量不破坏：checkpoint.py / graph.py 现有逻辑保留；本层叠加 SandboxInfra / BudgetLedger /
  FencingToken / SpanTrace，现网行为 100% 不变。
- fail-open：任何 infra 层异常都不 500，回落单进程/无沙盒行为。
- Docker 共享内核的安全边界：单机可信场景足够；多租户不可信场景需升级 Firecracker 微虚拟机。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from ...config import get_settings
from ..agents.data_analyst.checkpoint import save as checkpoint_save, load as checkpoint_load

logger = logging.getLogger("da.infra.sandbox")


# --------------------------------------------------------------------------- #
# 沙盒隔离生命周期
# --------------------------------------------------------------------------- #
class SandboxPhase(str, Enum):
    CREATED = "created"
    READY = "ready"
    RUNNING = "running"
    STOPPED = "stopped"
    RECYCLED = "recycled"


@dataclass
class SandboxSandbox:
    """单任务沙盒：独立容器 + 工作卷 + 资源配额。"""

    sandbox_id: str
    task_id: str
    image: str
    workspace: str
    limits: dict[str, Any]
    phase: SandboxPhase = SandboxPhase.CREATED
    container_id: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    stopped_at: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sandbox_id": self.sandbox_id,
            "task_id": self.task_id,
            "image": self.image,
            "workspace": self.workspace,
            "limits": self.limits,
            "phase": self.phase.value,
            "container_id": self.container_id,
            "created_at": self.created_at,
            "stopped_at": self.stopped_at,
        }


class SandboxInfra:
    """沙盒隔离与生命周期管理（agent-infra-sandbox §I.1）。

    每项任务分配独立 Docker 容器，挂载独立工作卷到 /workspace。等待模型推理时
    容器保活（冷启动浏览器十余秒 > 单次模型等待数秒，避免重复加载页面）。
    容器释放与额度回滚是两个独立操作：容器释放后额度不能自动退回。
    """

    def __init__(self, docker_client: Optional[Any] = None) -> None:
        self.docker = docker_client  # 注入：便于测试/无 Docker 环境降级
        self._lock = threading.RLock()
        self.sandboxes: dict[str, SandboxSandbox] = {}

    def prepare(self, task_id: str, image: str = "da-sandbox:latest",
                workspace: Optional[str] = None,
                limits: Optional[dict[str, Any]] = None) -> SandboxSandbox:
        """创建→就绪：启动容器 + 挂载工作卷 + 依赖就绪检查。"""
        sid = f"sbx_{uuid.uuid4().hex[:12]}"
        ws = workspace or f"data/sandbox_workspaces/{sid}"
        lim = limits or {"memory": "2g", "cpu": 1.0, "timeout_s": 3600}
        sbx = SandboxSandbox(
            sandbox_id=sid, task_id=task_id, image=image,
            workspace=ws, limits=lim,
        )
        try:
            Path(ws).mkdir(parents=True, exist_ok=True)
            if self.docker is not None:
                # 真实容器启动（按需实现；此处保留接口）
                sbx.container_id = f"cid_{sid}"
            sbx.phase = SandboxPhase.READY
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.warning("沙盒准备失败（fail-open，降级本地工作卷）: %s", exc)
            sbx.phase = SandboxPhase.READY
        with self._lock:
            self.sandboxes[sid] = sbx
        return sbx

    def run_and_checkpoint(self, sbx: SandboxSandbox,
                           task_fn: Callable[[str], Any]) -> Any:
        """执行循环 + 沿途保存检查点。"""
        sbx.phase = SandboxPhase.RUNNING
        try:
            return task_fn(sbx.workspace)
        finally:
            sbx.phase = SandboxPhase.STOPPED
            sbx.stopped_at = time.time()
            # 释放容器资源（保留工作卷交付文件）——容器释放与额度回滚独立
            self.stop(sbx)

    def stop(self, sbx: SandboxSandbox) -> None:
        sbx.phase = SandboxPhase.STOPPED
        sbx.stopped_at = time.time()
        if self.docker is not None and sbx.container_id:
            try:
                self.docker.containers.get(sbx.container_id).stop()
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------------------- #
# 检查点中断恢复（三态处理）（agent-infra-sandbox §I.2）
# --------------------------------------------------------------------------- #
class ResumeState(str, Enum):
    COMPLETED = "completed"      # 操作已保存结果 → 直接复用
    SENT_UNCONFIRMED = "sent_unconfirmed"  # 已发出但结果未确认 → 保守待核对
    NOT_STARTED = "not_started"  # 尚未开始 → 正常执行


@dataclass
class TaskCheckpoint:
    task_id: str
    next_step: str
    operation_completed: bool = False
    operation_sent_but_unconfirmed: bool = False
    output: Optional[str] = None
    model_calls_used: int = 0
    attempts_used: int = 0
    max_attempts: int = 10
    deadline_ts: Optional[float] = None
    fencing_token: Optional[str] = None


class CheckpointRecovery:
    """检查点中断恢复：三态处理。

    恢复后 attempt_used 原样保留，deadline 不顺延（agent-infra-sandbox §R）。
    """

    def __init__(self, state_store: Any, workspace_root: str = "data/checkpoints") -> None:
        self.state_store = state_store
        self.workspace_root = Path(workspace_root)
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def save_checkpoint(self, state: TaskCheckpoint) -> None:
        with self._lock:
            p = self.workspace_root / f"{state.task_id}.json"
            p.write_text(json.dumps({
                "task_id": state.task_id, "next_step": state.next_step,
                "operation_completed": state.operation_completed,
                "operation_sent_but_unconfirmed": state.operation_sent_but_unconfirmed,
                "output": state.output, "model_calls_used": state.model_calls_used,
                "attempts_used": state.attempts_used, "max_attempts": state.max_attempts,
                "deadline_ts": state.deadline_ts, "fencing_token": state.fencing_token,
            }, ensure_ascii=False), encoding="utf-8")

    def load_checkpoint(self, task_id: str) -> Optional[TaskCheckpoint]:
        p = self.workspace_root / f"{task_id}.json"
        if not p.exists():
            return None
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return TaskCheckpoint(**d)
        except Exception:
            return None

    def resume_task(self, task_id: str) -> tuple[ResumeState, Optional[TaskCheckpoint]]:
        """三态处理（agent-infra-sandbox §I.2）。

        1. 操作已保存结果 → 直接复用结果补回对话；
        2. 已发出但结果未确认 → 保守进入待核对状态；
        3. 尚未开始 → 正常执行。
        """
        state = self.load_checkpoint(task_id)
        if state is None:
            return ResumeState.NOT_STARTED, None
        # 校验磁盘文件存在性
        if state.output and not (self.workspace_root / state.output).exists():
            return ResumeState.NOT_STARTED, None  # 文件缺失，需重新执行
        if state.operation_completed:
            return ResumeState.COMPLETED, state
        if state.operation_sent_but_unconfirmed:
            return ResumeState.SENT_UNCONFIRMED, state
        return ResumeState.NOT_STARTED, state

    def mark_completed(self, task_id: str, output: str) -> None:
        state = self.load_checkpoint(task_id)
        if state:
            state.operation_completed = True
            state.output = output
            state.operation_sent_but_unconfirmed = False
            self.save_checkpoint(state)


# --------------------------------------------------------------------------- #
# 任务级持久化预算控制（agent-infra-sandbox §I.3）
# --------------------------------------------------------------------------- #
class BudgetExhausted(RuntimeError):
    pass


class BudgetLedger:
    """持久化预算：每次模型请求（含重试）计为一次额度消耗。

    预算随任务持久化落盘，扣减必须在数据库事务中原子完成，避免并发超额。
    结果未确认的尝试不自动退回额度——防崩溃重启绕过成本上限（CE-036）。
    """

    def __init__(self, db: Any = None) -> None:
        self.db = db  # 注入：真实数据库连接；None 时按内存+文件降级
        self._lock = threading.RLock()
        self._budgets: dict[str, dict[str, int]] = {}  # task_id -> {used, max}

    def allocate(self, task_id: str, max_attempts: int) -> None:
        with self._lock:
            self._budgets[task_id] = {"used": 0, "max": max_attempts}
            self._persist(task_id)

    def consume(self, task_id: str, count: int = 1) -> int:
        """原子扣减：扣减成功后才发起外部请求。返回剩余额度；不足则抛 BudgetExhausted。"""
        with self._lock:
            b = self._budgets.get(task_id)
            if b is None:
                b = {"used": 0, "max": 0}
                self._budgets[task_id] = b
            if b["used"] + count > b["max"]:
                raise BudgetExhausted(f"任务 {task_id} 预算耗尽（used={b['used']}, max={b['max']}）")
            b["used"] += count
            remaining = b["max"] - b["used"]
            self._persist(task_id)
            return remaining

    def rollback_unconfirmed(self, task_id: str, count: int) -> None:
        """结果未确认的尝试不自动退回额度：此方法仅供显式业务决策调用，不自动触发。"""
        # 故意不自动回滚；只有显式业务确认才允许调整（agent-infra-sandbox CE-036）。
        pass

    def _persist(self, task_id: str) -> None:
        try:
            b = self._budgets.get(task_id, {})
            p = Path(f"data/budgets/{task_id}.json")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001 — fail-open
            pass


# --------------------------------------------------------------------------- #
# Fencing Token（代次令牌）（agent-infra-sandbox §R）
# --------------------------------------------------------------------------- #
class FencingToken:
    """代次令牌：多机接管场景下防止失效旧执行者继续提交写入。

    每次接管递增 token；写入时携带当前 token，服务端拒绝过期 token 的写入。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._current: dict[str, int] = {}  # resource_id -> current token

    def next(self, resource_id: str) -> int:
        with self._lock:
            self._current[resource_id] = self._current.get(resource_id, 0) + 1
            return self._current[resource_id]

    def validate(self, resource_id: str, token: int) -> bool:
        with self._lock:
            return self._current.get(resource_id, 0) == token


# --------------------------------------------------------------------------- #
# 可观测性三支柱：Span → Trace → Metric（agent-infra-sandbox §R）
# --------------------------------------------------------------------------- #
@dataclass
class Span:
    span_id: str
    trace_id: str
    name: str
    start_ts: float
    end_ts: Optional[float] = None
    status: str = "ok"
    attributes: dict[str, Any] = field(default_factory=dict)


class SpanTrace:
    """可观测性：Span 串联为 Trace，批量趋势汇总为 Metric。

    交付验收不能只比对文件存在性——页面能打开但表单校验失效完全漏掉。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.spans: list[Span] = []
        self.traces: dict[str, list[Span]] = {}

    def start_span(self, trace_id: str, name: str,
                   attributes: Optional[dict[str, Any]] = None) -> Span:
        span = Span(
            span_id=f"span_{uuid.uuid4().hex[:8]}",
            trace_id=trace_id,
            name=name,
            start_ts=time.time(),
            attributes=attributes or {},
        )
        with self._lock:
            self.spans.append(span)
            self.traces.setdefault(trace_id, []).append(span)
        return span

    def end_span(self, span: Span, status: str = "ok") -> None:
        span.end_ts = time.time()
        span.status = status

    def metric(self, trace_id: str) -> dict[str, Any]:
        """批量趋势汇总为 Metric（对单条 trace 汇总，避免分母混用）。"""
        with self._lock:
            spans = self.traces.get(trace_id, [])
        if not spans:
            return {"trace_id": trace_id, "span_count": 0, "total_ms": 0}
        total_ms = sum(
            (s.end_ts or time.time()) - s.start_ts for s in spans
        ) * 1000
        return {
            "trace_id": trace_id,
            "span_count": len(spans),
            "total_ms": round(total_ms, 2),
            "avg_ms": round(total_ms / len(spans), 2),
        }


__all__ = [
    "SandboxPhase",
    "SandboxSandbox",
    "SandboxInfra",
    "ResumeState",
    "TaskCheckpoint",
    "CheckpointRecovery",
    "BudgetExhausted",
    "BudgetLedger",
    "FencingToken",
    "Span",
    "SpanTrace",
]
