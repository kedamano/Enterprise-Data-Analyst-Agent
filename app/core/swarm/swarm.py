"""Swarm — a shared board for several analysis threads.

Inspired by Alma's ``docs/swarm.md``. A swarm has a coordinator, workers and
helpers, one or more channels, and a shared post stream. ``@name`` wakes a
member, ``@all`` wakes everyone, ``@you`` addresses the person, ``#channel``
references a channel, and ``[done]`` marks a member's piece finished. A stall
monitor posts to the coordinator when nobody has worked for a while.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, new_id, now
from ..alma.sqlite_store import SqliteJsonStore

_DEFAULT_PATH = Path("data") / "alma.db"
_MENTION_RE = re.compile(r"@([A-Za-z0-9_\-\u4e00-\u9fff]+)")
_CHANNEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")
_ROLES = ("coordinator", "worker", "helper", "you", "monitor")


class SwarmMember(BaseModel):
    name: str
    role: str = "worker"
    status: str = "idle"  # idle | working | done | stalled
    parent: str = ""
    done: bool = False
    last_seen: float = Field(default_factory=now)
    joined_at: float = Field(default_factory=now)


class SwarmChannel(BaseModel):
    name: str
    description: str = ""
    archived: bool = False
    created_at: float = Field(default_factory=now)


class SwarmPost(BaseModel):
    seq: int
    agent: str
    text: str
    time: float = Field(default_factory=now)
    channel: str = "main"
    to: list[str] = Field(default_factory=list)
    all: bool = False
    kind: str = "post"  # post | brief | done | stall | plan
    refs: list[str] = Field(default_factory=list)


class Swarm(BaseModel):
    id: str
    title: str
    task: str
    channels: list[SwarmChannel] = Field(default_factory=list)
    members: list[SwarmMember] = Field(default_factory=list)
    posts: list[SwarmPost] = Field(default_factory=list)
    plan: dict[str, Any] = Field(default_factory=dict)
    lead_id: str = ""
    tenant: str = ""
    stall_count: int = 0
    last_stall_at: float = 0.0
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


class SwarmStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="swarms")

    def _load(self) -> list[Swarm]:
        try:
            data = self._db.load({"version": 1, "swarms": []})
            if isinstance(data, dict):
                data = data.get("swarms", [])
            return [Swarm.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, swarms: list[Swarm]) -> None:
        self._db.save({"version": 1, "swarms": [x.model_dump() for x in swarms]})

    def list_swarms(self, tenant: str | None = None) -> list[Swarm]:
        with self._lock:
            rows = self._load()
        if tenant:
            rows = [s for s in rows if (s.tenant or "default") == tenant]
        return rows

    def get_swarm(self, swarm_id: str, tenant: str | None = None) -> Optional[Swarm]:
        with self._lock:
            for s in self._load():
                if s.id == swarm_id or s.title == swarm_id:
                    if tenant and (s.tenant or "default") != tenant:
                        return None
                    return s
            return None

    def create_swarm(self, title: str, task: str, coordinator: str = "coordinator", tenant: str = "") -> Swarm:
        title = (title or "").strip() or "分析协作"
        task = (task or "").strip()
        if not task:
            raise ValueError("task is required")
        swarm = Swarm(
            id=new_id("sw"),
            title=title,
            task=task,
            channels=[SwarmChannel(name="main", description="主频道")],
            members=[
                SwarmMember(name=coordinator, role="coordinator", status="idle"),
                SwarmMember(name="you", role="you", status="idle"),
            ],
            plan={"goal": task, "steps": []},
            tenant=tenant or "",
        )
        swarm.posts.append(
            SwarmPost(
                seq=1,
                agent=coordinator,
                text=f"任务简报：{task}",
                channel="main",
                kind="brief",
            )
        )
        with self._lock:
            swarms = self._load()
            swarms.append(swarm)
            self._save(swarms)
        self._record("?", "swarm", swarm.id)
        return swarm

    def add_member(self, swarm_id: str, name: str, role: str = "worker", parent: str = "") -> Optional[SwarmMember]:
        name = (name or "").strip()
        if not name:
            raise ValueError("member name is required")
        if role not in _ROLES:
            raise ValueError(f"unknown role: {role}")
        with self._lock:
            swarms = self._load()
            for s in swarms:
                if s.id != swarm_id and s.title != swarm_id:
                    continue
                if any(m.name == name for m in s.members):
                    raise ValueError("member already exists")
                member = SwarmMember(name=name, role=role, parent=parent)
                s.members.append(member)
                s.updated_at = now()
                self._save(swarms)
                return member
            return None

    def create_channel(self, swarm_id: str, name: str, description: str = "") -> Optional[SwarmChannel]:
        name = (name or "").strip().lower()
        if not _CHANNEL_RE.match(name):
            raise ValueError("channel name must match [a-z0-9][a-z0-9_-]{0,30}")
        with self._lock:
            swarms = self._load()
            for s in swarms:
                if s.id != swarm_id and s.title != swarm_id:
                    continue
                if any(c.name == name for c in s.channels):
                    raise ValueError("channel already exists")
                ch = SwarmChannel(name=name, description=description or "")
                s.channels.append(ch)
                s.updated_at = now()
                self._save(swarms)
                return ch
            return None

    def post(
        self,
        swarm_id: str,
        agent: str,
        text: str,
        *,
        channel: str = "main",
        to: list[str] | None = None,
        all: bool = False,
        kind: str = "post",
    ) -> Optional[SwarmPost]:
        agent = (agent or "").strip()
        text = (text or "").strip()
        if not agent or not text:
            raise ValueError("agent and text are required")
        with self._lock:
            swarms = self._load()
            for s in swarms:
                if s.id != swarm_id and s.title != swarm_id:
                    continue
                if not any(c.name == channel for c in s.channels):
                    raise ValueError(f"unknown channel: {channel}")
                mentions = _MENTION_RE.findall(text)
                targets = list(dict.fromkeys([*(to or []), *mentions]))
                all_flag = bool(all or "all" in targets)
                targets = [t for t in targets if t != "all"]
                refs = [f"#{m}" for m in re.findall(r"#([A-Za-z0-9_-]+)", text)]
                post = SwarmPost(
                    seq=len(s.posts) + 1,
                    agent=agent,
                    text=text,
                    channel=channel,
                    to=targets,
                    all=all_flag,
                    kind="done" if (kind == "done" or "[done]" in text) else kind,
                    refs=refs,
                )
                s.posts.append(post)
                s.updated_at = now()
                if agent != "monitor":
                    s.stall_count = 0
                    s.last_stall_at = 0.0
                for m in s.members:
                    if m.name == agent:
                        m.last_seen = now()
                        if post.kind == "done":
                            m.done = True
                            m.status = "done"
                        elif m.role not in ("you", "monitor"):
                            m.status = "working"
                    elif all_flag or m.name in targets:
                        if m.role not in ("you", "monitor"):
                            m.status = "working"
                            m.last_seen = now()
                self._save(swarms)
                return post
            return None

    def read(
        self,
        swarm_id: str,
        *,
        channel: str | None = None,
        since: int = 0,
        limit: int = 200,
    ) -> list[SwarmPost]:
        swarm = self.get_swarm(swarm_id)
        if swarm is None:
            return []
        posts = [p for p in swarm.posts if p.seq > since and (not channel or p.channel == channel)]
        return posts[-max(1, min(600, int(limit or 200))):]

    def stall_check(
        self,
        swarm_id: str,
        *,
        now_ts: float | None = None,
        idle_seconds: float = 180.0,
        repeat_seconds: float = 600.0,
        max_stalls: int = 3,
        lead_store: Any | None = None,
        board_store: Any | None = None,
    ) -> Optional[SwarmPost]:
        current = now_ts if now_ts is not None else time.time()
        with self._lock:
            swarms = self._load()
            for s in swarms:
                if s.id != swarm_id and s.title != swarm_id:
                    continue
                if s.stall_count >= max_stalls:
                    return None
                if s.last_stall_at and current - s.last_stall_at < repeat_seconds:
                    return None
                if any(
                    m.status == "working" and current - m.last_seen < idle_seconds
                    for m in s.members
                    if m.role in ("worker", "helper")
                ):
                    return None
                last_activity = max([p.time for p in s.posts] or [s.created_at])
                if current - last_activity < idle_seconds:
                    return None
                waiting = [m.name for m in s.members if m.role in ("worker", "helper") and not m.done]
                coordinator = next((m.name for m in s.members if m.role == "coordinator"), "coordinator")
                text = (
                    f"[stall] 已 {int(idle_seconds)}s 无进展；"
                    f"等待：{', '.join(waiting) or '无'}；未完成：{', '.join(waiting) or '无'}"
                )
                post = SwarmPost(
                    seq=len(s.posts) + 1,
                    agent="monitor",
                    text=text,
                    channel="main",
                    to=[coordinator],
                    kind="stall",
                )
                s.posts.append(post)
                s.stall_count += 1
                s.last_stall_at = current
                s.updated_at = current
                for m in s.members:
                    if m.role in ("worker", "helper") and not m.done:
                        m.status = "stalled"
                self._save(swarms)
                self._record("?", "swarm", s.id)
                if s.lead_id:
                    self._followup_lead(s, text, lead_store=lead_store, board_store=board_store)
                return post
            return None

    def _followup_lead(
        self,
        swarm: Swarm,
        text: str,
        *,
        lead_store: Any | None = None,
        board_store: Any | None = None,
    ) -> None:
        try:
            if lead_store is None:
                from ..lead.lead_service import get_service as get_lead_service

                lead_store = get_lead_service()
            lead = lead_store.get_lead(swarm.lead_id)
            if lead is None or not lead.board_id:
                return
            if board_store is None:
                from ..boards.analysis_board import get_service as get_board_service

                board_store = get_board_service()
            board_store.add_card(
                lead.board_id,
                f"停滞跟进：{swarm.title}",
                body=text,
                source=f"swarm:{swarm.id}:stall",
            )
        except Exception:
            pass

    def link_lead(self, swarm_id: str, lead_id: str) -> Optional[Swarm]:
        with self._lock:
            swarms = self._load()
            for s in swarms:
                if s.id != swarm_id and s.title != swarm_id:
                    continue
                s.lead_id = str(lead_id or "")
                s.updated_at = now()
                self._save(swarms)
                return s
            return None

    def post_to_card(
        self,
        swarm_id: str,
        seq: int,
        board_id: str,
        *,
        board_store: Any | None = None,
    ) -> Optional[dict[str, Any]]:
        swarm = self.get_swarm(swarm_id)
        if swarm is None:
            return None
        post = next((p for p in swarm.posts if p.seq == seq), None)
        if post is None:
            return None
        if board_store is None:
            from ..boards.analysis_board import get_service as get_board_service

            board_store = get_board_service()
        title = post.text.strip().splitlines()[0][:120] or f"协作帖子 #{seq}"
        body = f"来自协作板「{swarm.title}」#{seq}（{post.agent}）：\n{post.text}"
        card = board_store.add_card(
            board_id,
            title,
            body=body,
            assignee=(post.to[0] if post.to else post.agent),
            source=f"swarm:{swarm.id}:{seq}",
        )
        if card is None:
            return None
        return card.model_dump()

    def delete_swarm(self, swarm_id: str) -> bool:
        with self._lock:
            swarms = self._load()
            kept = [s for s in swarms if s.id != swarm_id and s.title != swarm_id]
            if len(kept) == len(swarms):
                return False
            self._save(kept)
            return True

    def _record(self, mark: str, kind: str, thread_id: str) -> None:
        try:
            from ..rearview.ledger import get_service as get_rearview

            get_rearview().record(chain=["turn", "task", "swarm"], mark=mark, kind=kind, thread_id=thread_id)
        except Exception:
            pass


_service: Optional[SwarmStore] = None
_service_lock = threading.Lock()


def get_service() -> SwarmStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = SwarmStore()
    return _service


def set_service(service: Optional[SwarmStore]) -> None:
    global _service
    _service = service


__all__ = [
    "Swarm",
    "SwarmChannel",
    "SwarmMember",
    "SwarmPost",
    "SwarmStore",
    "get_service",
    "set_service",
]
