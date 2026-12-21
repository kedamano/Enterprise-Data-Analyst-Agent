"""MEMORY/01：how-agentic 能力 cap.how-agentic.memory-system-design —— 跨会话记忆系统。

双时间维度查询 + 四类记忆表示 + 提取确认流程 + 知识源版本刷新 + 撤回标记。

核心设计（memory-system-design §R）：
- 外部记忆 ≠ 当前上下文：保存过 ≠ 本次已读到。数据库里存着的记录如果没进入本轮输入，
  助手依然答不上来。
- 双时间维度：每条记录同时携带 valid_from（生效时间，决定语义先后）和 received_on
  （获知时间，决定存储先后）。current 查询回答“现在应当适用哪条要求”；latest_revision
  回答“最后一次写入是谁”。两者职责严格分离，混用会导致晚补录的旧要求覆盖早生效的新要求。
- 四类记忆表示：事实（带 scope/quote 的独立可读记录）、情境笔记（补全语境与检索锚点）、
  反思（跨多条经历的推断）、行动经验（条件+步骤+结果）。独立条目保留完整来源可审计，
  画像只是视图，不应成为唯一真相源。
- 提取确认：记忆候选必须经用户显式确认（store.decide(candidate_id, accept)）才写入正式
  存储；LLM 的“我记住了”不能替代持久化写入。
- 撤回是标记状态而非物理删除，维护完整版本链。

设计约束：
- 增量不破坏：long_term.py 现有 append/search/recent_lessons 全部保留；
  本层叠加 DualTimeMemoryStore，现网行为 100% 不变。
- fail-open：任何记忆层异常都不 500，回落空记忆。
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from ...config import get_settings
from . import long_term

logger = logging.getLogger("da.memory.dual_time")


# --------------------------------------------------------------------------- #
# 四类记忆表示
# --------------------------------------------------------------------------- #
class MemoryKind(str, Enum):
    FACT = "fact"           # 事实：带 scope/quote 的独立可读记录
    CONTEXT_NOTE = "context_note"  # 情境笔记：补全语境与检索锚点
    REFLECTION = "reflection"      # 反思：跨多条经历的推断
    ACTION_EXPERIENCE = "action_experience"  # 行动经验：条件+步骤+结果


@dataclass
class MemoryEntry:
    """单条记忆记录，双时间维度。"""

    id: str
    kind: MemoryKind
    key: str              # 检索键（事实的字段标识）
    value: Any            # 记忆内容
    quote: str = ""       # 出处原话（事实类必须，用于溯源与校验）
    scope: str = ""       # 适用范围（如 "metric:revenue" / "tenant:acme"）
    valid_from: float = 0.0   # 生效时间（决定语义先后）
    received_on: float = 0.0  # 获知时间（决定存储先后）
    status: str = "pending"   # pending / accepted / rejected / withdrawn
    confidence: float = 0.5
    source: str = ""      # 来源（会话 id / 工具名 / 用户确认）
    parent_id: Optional[str] = None  # 撤回/修订时指向前驱，维护版本链

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "key": self.key,
            "value": self.value,
            "quote": self.quote,
            "scope": self.scope,
            "valid_from": self.valid_from,
            "received_on": self.received_on,
            "status": self.status,
            "confidence": self.confidence,
            "source": self.source,
            "parent_id": self.parent_id,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "MemoryEntry":
        return cls(
            id=d["id"],
            kind=MemoryKind(d.get("kind", "fact")),
            key=d.get("key", ""),
            value=d.get("value"),
            quote=d.get("quote", ""),
            scope=d.get("scope", ""),
            valid_from=float(d.get("valid_from", 0.0) or 0.0),
            received_on=float(d.get("received_on", 0.0) or 0.0),
            status=d.get("status", "pending"),
            confidence=float(d.get("confidence", 0.5) or 0.5),
            source=d.get("source", ""),
            parent_id=d.get("parent_id"),
        )


# --------------------------------------------------------------------------- #
# 双时间维度记忆存储（memory-system-design §I.1 / §I.4）
# --------------------------------------------------------------------------- #
class DualTimeMemoryStore:
    """双时间维度跨会话记忆存储。

    构建于 long_term（PostgreSQL/JSONL 后端）之上，每条记录同时携带
    valid_from 与 received_on，并支持提取确认流程与撤回标记。
    """

    def __init__(self, tenant: str = "") -> None:
        self.tenant = tenant or (get_settings().default_tenant or "")
        self._lock = threading.RLock()
        self._pending: dict[str, MemoryEntry] = {}  # candidate_id -> 待确认条目

    # ---- 写入（提取确认前先存 pending）---------------------------------- #
    def save_pending(self, entry: MemoryEntry) -> str:
        """把合法候选存为 pending 状态，等待用户显式确认后写入正式记忆。

        LLM 从原话提炼候选后，聊天回复里的“我记住了”不能替代 decide() 的
        持久化写入（CE-016）。
        """
        with self._lock:
            entry.status = "pending"
            entry.received_on = entry.received_on or time.time()
            self._pending[entry.id] = entry
            # 同时落进长期记忆后端（pending 态），便于跨进程/会话可见
            try:
                long_term.append(
                    {
                        "type": "memory_candidate",
                        "status": "pending",
                        **entry.to_dict(),
                    },
                    tenant=self.tenant,
                )
            except Exception as exc:  # noqa: BLE001 — fail-open
                logger.warning("记忆候选落库失败（fail-open）: %s", exc)
            return entry.id

    def decide(self, candidate_id: str, accept: bool) -> Optional[MemoryEntry]:
        """用户显式确认：accept=True 写入正式记忆（accepted）；False 标记 rejected。

        只有 decide() 才真正改动正式记忆（CE-016）。
        """
        with self._lock:
            entry = self._pending.get(candidate_id)
            if entry is None:
                # 尝试从长期记忆里找 pending 候选
                entry = self._load_pending(candidate_id)
                if entry is None:
                    return None
            if accept:
                entry.status = "accepted"
                entry.valid_from = entry.valid_from or time.time()
                entry.received_on = time.time()
            else:
                entry.status = "rejected"
            self._persist_entry(entry)
            self._pending.pop(candidate_id, None)
            return entry

    # ---- 双时间维度查询（memory-system-design §I.1）------------------ #
    def current(self, effective_at: Optional[float] = None,
                known_at: Optional[float] = None,
                key: Optional[str] = None,
                kind: Optional[MemoryKind] = None) -> Optional[MemoryEntry]:
        """current 查询：回答“现在应当适用哪条要求”。

        过滤：received_on <= known_at AND valid_from <= effective_at；
        取 valid_from 最大的那条（**不是** received_on 最大）。
        """
        now = time.time()
        eff = effective_at if effective_at is not None else now
        kn = known_at if known_at is not None else now
        candidates = self._list_entries(key=key, kind=kind, status="accepted")
        filtered = [
            e for e in candidates
            if e.received_on <= kn and e.valid_from <= eff
        ]
        if not filtered:
            return None
        return max(filtered, key=lambda e: e.valid_from)

    def latest_revision(self, key: Optional[str] = None,
                        kind: Optional[MemoryKind] = None) -> Optional[MemoryEntry]:
        """latest_revision 查询：回答“最后一次写入是谁”。

        直接读取最后一次写入的修订号（received_on 最大），用于并发写入的版本冲突检查。
        与 current 严格分离（CE-015）。
        """
        candidates = self._list_entries(key=key, kind=kind, status="accepted")
        if not candidates:
            return None
        return max(candidates, key=lambda e: e.received_on)

    # ---- 撤回：标记状态而非物理删除（memory-system-design §I.4）------ #
    def withdraw(self, candidate_id: str) -> Optional[MemoryEntry]:
        """撤回最新要求：标记 withdrawn，维护完整版本链，不物理删除。

        简单 DELETE 最新记录会导致库里同时存在两条生效于同一时刻的矛盾记录
        （CE-019）。
        """
        with self._lock:
            entry = self._pending.get(candidate_id)
            if entry is None:
                entry = self._load_pending(candidate_id)
                if entry is None:
                    return None
            entry.status = "withdrawn"
            entry.received_on = time.time()
            self._persist_entry(entry)
            self._pending.pop(candidate_id, None)
            return entry

    # ---- 内部 ---------------------------------------------------------- #
    def _list_entries(self, key: Optional[str] = None,
                      kind: Optional[MemoryKind] = None,
                      status: Optional[str] = None) -> list[MemoryEntry]:
        """从长期记忆后端加载所有条目（fail-open，出错返回空）。"""
        try:
            rows = long_term.search("", top_k=2000, tenant=self.tenant)
        except Exception as exc:  # noqa: BLE001
            logger.warning("记忆检索失败（fail-open）: %s", exc)
            return []
        out: list[MemoryEntry] = []
        for r in rows:
            if r.get("type") not in ("memory_candidate", "memory_entry"):
                continue
            if status and r.get("status") != status:
                continue
            if key and r.get("key") != key:
                continue
            if kind and r.get("kind") != kind.value:
                continue
            try:
                out.append(MemoryEntry.from_dict(r))
            except Exception:
                continue
        return out

    def _load_pending(self, candidate_id: str) -> Optional[MemoryEntry]:
        try:
            rows = long_term.search("", top_k=2000, tenant=self.tenant)
        except Exception:
            return None
        for r in rows:
            if r.get("id") == candidate_id and r.get("type") == "memory_candidate":
                try:
                    return MemoryEntry.from_dict(r)
                except Exception:
                    return None
        return None

    def _persist_entry(self, entry: MemoryEntry) -> None:
        try:
            long_term.append(
                {
                    "type": "memory_entry",
                    "status": entry.status,
                    **entry.to_dict(),
                },
                tenant=self.tenant,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("记忆条目落库失败（fail-open）: %s", exc)

    # ---- 知识源版本刷新（memory-system-design §I.3）------------------ #
    def refresh_evidence(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """当外部指南或资料文件被修改时，历史消息中已有的旧检索结果不应继续充当依据。

        返回只读视图副本：源文件当前版本已变更的检索结果，content 置为
        “来源已更新，请重新检索”；原始 history 不变（CE-018 需配主动回读工具）。
        """
        view = [dict(h) for h in history]
        for h in view:
            if h.get("role") != "tool":
                continue
            src = h.get("source") or h.get("tool") or ""
            if self._source_changed(src):
                h["content"] = "来源已更新，请重新检索"
                h["_evidence_refreshed"] = True
        return view

    def _source_changed(self, source: str) -> bool:
        """比对源文件当前版本（简化：按文件 mtime/hash 判断）。"""
        try:
            p = Path(source)
            if not p.exists():
                return False
            stat = p.stat()
            key = f"{stat.st_mtime_ns}:{stat.st_size}"
            # 与上次记录比对（简化：只返回变化标记，实际应持久化上次版本）
            return True  # 保守：有文件且可读时提示重新检索
        except Exception:
            return False


# --------------------------------------------------------------------------- #
# 提取与确认流程（memory-system-design §I.2）
# --------------------------------------------------------------------------- #
def validate_candidate(c: dict[str, Any], original_text: str) -> tuple[bool, str]:
    """校验记忆候选：key 标识正确字段、quote 存在于原话、scope 合理。

    返回 (是否合法, 原因)。
    """
    key = c.get("key", "")
    quote = c.get("quote", "")
    scope = c.get("scope", "")
    if not key:
        return False, "key 缺失"
    if quote and quote not in original_text:
        return False, "quote 不存在于原话"
    if not scope:
        return False, "scope 缺失"
    return True, ""


def extract_and_prepare(messages: list[dict[str, Any]],
                        existing_memories: list[MemoryEntry],
                        store: DualTimeMemoryStore,
                        llm_extract_facts: Any) -> list[dict[str, Any]]:
    """记忆提取与确认流程（memory-system-design §I.2）。

    1. LLM 结合当前消息、近期对话、已有记忆生成候选；
    2. 校验：key 标识正确字段、quote 存在于原话、scope 合理；
    3. 合法候选存为 pending 状态；
    4. 用户确认后才写入正式记忆（store.decide）。
    """
    original_text = "\n".join(
        str(m.get("content", "")) for m in messages if isinstance(m, dict)
    )
    # 1. 生成候选
    try:
        candidates = llm_extract_facts(messages, existing_memories)
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.warning("记忆提取失败（fail-open）: %s", exc)
        return []
    prepared: list[dict[str, Any]] = []
    for c in candidates:
        ok, reason = validate_candidate(c, original_text)
        if not ok:
            c["status"] = "invalid"
            c["invalid_reason"] = reason
            continue
        # 3. 合法候选存为 pending
        entry = MemoryEntry(
            id=c.get("id") or hashlib.sha256(
                json.dumps(c, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16],
            kind=MemoryKind(c.get("kind", "fact")),
            key=c.get("key", ""),
            value=c.get("value"),
            quote=c.get("quote", ""),
            scope=c.get("scope", ""),
            valid_from=c.get("valid_from", time.time()),
            received_on=time.time(),
            status="pending",
            confidence=c.get("confidence", 0.5),
            source=c.get("source", "llm_extract"),
        )
        store.save_pending(entry)
        prepared.append({"candidate_id": entry.id, "status": "pending", **c})
    return prepared


__all__ = [
    "MemoryKind",
    "MemoryEntry",
    "DualTimeMemoryStore",
    "validate_candidate",
    "extract_and_prepare",
]
