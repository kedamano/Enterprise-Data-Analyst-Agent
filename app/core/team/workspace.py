"""Team workspace — shared boards, reports, semantic packs and submissions.

Inspired by Alma's ``docs/team-workspace-design.md``. A workspace has members
with simple roles (owner / editor / viewer) and a submission protocol:
members submit analyses, semantic changes, reports or feedback; a reviewer
accepts or rejects them with a note.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, new_id, now

_DEFAULT_PATH = Path("data") / "team" / "workspaces.json"
_ROLES = ("owner", "editor", "viewer")
_KINDS = ("analysis", "semantic", "report", "feedback")
_DECISIONS = ("accepted", "rejected")


class TeamMember(BaseModel):
    id: str
    name: str
    role: str = "editor"
    email: str = ""
    joined_at: float = Field(default_factory=now)


class Submission(BaseModel):
    id: str
    author: str
    kind: str = "analysis"
    title: str
    content: str = ""
    status: str = "pending"  # pending | accepted | rejected
    reviewer: str = ""
    note: str = ""
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


class TeamWorkspace(BaseModel):
    id: str
    name: str
    description: str = ""
    members: list[TeamMember] = Field(default_factory=list)
    submissions: list[Submission] = Field(default_factory=list)
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


class TeamStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()

    def _load(self) -> list[TeamWorkspace]:
        if not self.path.exists():
            return []
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                return []
            data = json.loads(raw)
            if isinstance(data, dict):
                data = data.get("workspaces", [])
            return [TeamWorkspace.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, workspaces: list[TeamWorkspace]) -> None:
        atomic_write_json(self.path, {"version": 1, "workspaces": [w.model_dump() for w in workspaces]})

    def list_workspaces(self) -> list[TeamWorkspace]:
        with self._lock:
            return self._load()

    def get_workspace(self, workspace_id: str) -> Optional[TeamWorkspace]:
        with self._lock:
            for w in self._load():
                if w.id == workspace_id or w.name == workspace_id:
                    return w
            return None

    def create_workspace(self, name: str, owner: str = "owner", description: str = "") -> TeamWorkspace:
        name = (name or "").strip()
        owner = (owner or "").strip() or "owner"
        if not name:
            raise ValueError("workspace name is required")
        workspace = TeamWorkspace(
            id=new_id("team"),
            name=name,
            description=description or "",
            members=[TeamMember(id=new_id("m"), name=owner, role="owner")],
        )
        with self._lock:
            workspaces = self._load()
            workspaces.append(workspace)
            self._save(workspaces)
        return workspace

    def update_workspace(self, workspace_id: str, **patch: Any) -> Optional[TeamWorkspace]:
        with self._lock:
            workspaces = self._load()
            for i, w in enumerate(workspaces):
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                if patch.get("name"):
                    w.name = str(patch["name"]).strip()
                if patch.get("description") is not None:
                    w.description = str(patch["description"])
                w.updated_at = now()
                workspaces[i] = w
                self._save(workspaces)
                return w
            return None

    def delete_workspace(self, workspace_id: str) -> bool:
        with self._lock:
            workspaces = self._load()
            kept = [w for w in workspaces if w.id != workspace_id and w.name != workspace_id]
            if len(kept) == len(workspaces):
                return False
            self._save(kept)
            return True

    def add_member(
        self,
        workspace_id: str,
        name: str,
        role: str = "editor",
        email: str = "",
    ) -> Optional[TeamMember]:
        name = (name or "").strip()
        if not name:
            raise ValueError("member name is required")
        if role not in _ROLES:
            raise ValueError(f"role must be one of {', '.join(_ROLES)}")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                if any(m.name == name for m in w.members):
                    raise ValueError("member already exists")
                member = TeamMember(id=new_id("m"), name=name, role=role, email=email or "")
                w.members.append(member)
                w.updated_at = now()
                self._save(workspaces)
                return member
            return None

    def update_member_role(self, workspace_id: str, member_id: str, role: str) -> Optional[TeamMember]:
        if role not in _ROLES:
            raise ValueError(f"role must be one of {', '.join(_ROLES)}")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                for m in w.members:
                    if m.id != member_id:
                        continue
                    if m.role == "owner" and role != "owner" and sum(1 for x in w.members if x.role == "owner") <= 1:
                        raise ValueError("workspace must keep at least one owner")
                    m.role = role
                    w.updated_at = now()
                    self._save(workspaces)
                    return m
            return None

    def remove_member(self, workspace_id: str, member_id: str) -> bool:
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                target = next((m for m in w.members if m.id == member_id), None)
                if target is None:
                    return False
                if target.role == "owner" and sum(1 for x in w.members if x.role == "owner") <= 1:
                    raise ValueError("workspace must keep at least one owner")
                w.members = [m for m in w.members if m.id != member_id]
                w.updated_at = now()
                self._save(workspaces)
                return True
            return False

    def submit(
        self,
        workspace_id: str,
        author: str,
        kind: str,
        title: str,
        content: str = "",
    ) -> Optional[Submission]:
        author = (author or "").strip()
        title = (title or "").strip()
        if not author or not title:
            raise ValueError("author and title are required")
        if kind not in _KINDS:
            raise ValueError(f"kind must be one of {', '.join(_KINDS)}")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                if not any(m.name == author for m in w.members):
                    raise ValueError("author is not a workspace member")
                sub = Submission(
                    id=new_id("sub"),
                    author=author,
                    kind=kind,
                    title=title,
                    content=content or "",
                )
                w.submissions.append(sub)
                w.updated_at = now()
                self._save(workspaces)
                self._record("?", "team", w.id)
                return sub
            return None

    def review_submission(
        self,
        workspace_id: str,
        submission_id: str,
        reviewer: str,
        decision: str,
        note: str = "",
    ) -> Optional[Submission]:
        if decision not in _DECISIONS:
            raise ValueError(f"decision must be one of {', '.join(_DECISIONS)}")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                if not any(m.name == reviewer for m in w.members):
                    raise ValueError("reviewer is not a workspace member")
                for s in w.submissions:
                    if s.id != submission_id:
                        continue
                    s.status = decision
                    s.reviewer = reviewer
                    s.note = note or ""
                    s.updated_at = now()
                    w.updated_at = now()
                    self._save(workspaces)
                    self._record("✓" if decision == "accepted" else "!", "team", w.id)
                    return s
            return None

    def _record(self, mark: str, kind: str, thread_id: str) -> None:
        try:
            from ..rearview.ledger import get_service as get_rearview

            get_rearview().record(chain=["turn", "task", "team"], mark=mark, kind=kind, thread_id=thread_id)
        except Exception:
            pass


_service: Optional[TeamStore] = None
_service_lock = threading.Lock()


def get_service() -> TeamStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = TeamStore()
    return _service


def set_service(service: Optional[TeamStore]) -> None:
    global _service
    _service = service


__all__ = [
    "Submission",
    "TeamMember",
    "TeamStore",
    "TeamWorkspace",
    "get_service",
    "set_service",
]
