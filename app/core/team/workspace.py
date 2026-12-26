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
from ..alma.sqlite_store import SqliteJsonStore

_DEFAULT_PATH = Path("data") / "alma.db"
_ROLES = ("owner", "editor", "viewer")
_KINDS = ("analysis", "semantic", "report", "feedback")
_DECISIONS = ("accepted", "rejected")


class TeamMember(BaseModel):
    id: str
    name: str
    role: str = "editor"
    email: str = ""
    joined_at: float = Field(default_factory=now)


class SubmissionComment(BaseModel):
    id: str
    author: str
    text: str
    created_at: float = Field(default_factory=now)


class TeamActivity(BaseModel):
    id: str
    actor: str = ""
    action: str
    detail: str = ""
    created_at: float = Field(default_factory=now)


class Submission(BaseModel):
    id: str
    author: str
    kind: str = "analysis"
    title: str
    content: str = ""
    status: str = "pending"  # pending | accepted | rejected
    reviewer: str = ""
    note: str = ""
    assignee: str = ""
    due_at: float = 0.0
    comments: list[SubmissionComment] = Field(default_factory=list)
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


class TeamWorkspace(BaseModel):
    id: str
    name: str
    description: str = ""
    tenant: str = ""
    members: list[TeamMember] = Field(default_factory=list)
    submissions: list[Submission] = Field(default_factory=list)
    linked_boards: list[str] = Field(default_factory=list)
    linked_reports: list[str] = Field(default_factory=list)
    linked_semantic: list[str] = Field(default_factory=list)
    activities: list[TeamActivity] = Field(default_factory=list)
    presence: dict[str, float] = Field(default_factory=dict)
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


class TeamStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="team")

    def _load(self) -> list[TeamWorkspace]:
        try:
            data = self._db.load({"version": 1, "workspaces": []})
            if isinstance(data, dict):
                data = data.get("workspaces", [])
            return [TeamWorkspace.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, workspaces: list[TeamWorkspace]) -> None:
        self._db.save({"version": 1, "workspaces": [w.model_dump() for w in workspaces]})

    def list_workspaces(self, tenant: str | None = None) -> list[TeamWorkspace]:
        with self._lock:
            rows = self._load()
        if tenant:
            rows = [w for w in rows if (w.tenant or "default") == tenant]
        return rows

    def get_workspace(self, workspace_id: str, tenant: str | None = None) -> Optional[TeamWorkspace]:
        with self._lock:
            for w in self._load():
                if w.id == workspace_id or w.name == workspace_id:
                    if tenant and (w.tenant or "default") != tenant:
                        return None
                    return w
            return None

    def create_workspace(self, name: str, owner: str = "owner", description: str = "", tenant: str = "") -> TeamWorkspace:
        name = (name or "").strip()
        owner = (owner or "").strip() or "owner"
        if not name:
            raise ValueError("workspace name is required")
        workspace = TeamWorkspace(
            id=new_id("team"),
            name=name,
            description=description or "",
            tenant=tenant or "",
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

    def _log(self, workspace: TeamWorkspace, actor: str, action: str, detail: str = "") -> None:
        workspace.activities.append(
            TeamActivity(id=new_id("act"), actor=actor or "", action=action, detail=detail[:500])
        )
        workspace.activities = workspace.activities[-200:]

    def _role_of(self, workspace: TeamWorkspace, name: str) -> str:
        for m in workspace.members:
            if m.name == name:
                return m.role
        return ""

    def _check_actor(self, workspace: TeamWorkspace, actor: str | None, allowed: tuple[str, ...]) -> None:
        if not actor or actor == "anonymous":
            return
        role = self._role_of(workspace, actor)
        if role not in allowed:
            raise PermissionError(f"member {actor} role {role or 'none'} cannot perform this action")

    def add_member(
        self,
        workspace_id: str,
        name: str,
        role: str = "editor",
        email: str = "",
        actor: str | None = None,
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
                self._check_actor(w, actor, ("owner",))
                if any(m.name == name for m in w.members):
                    raise ValueError("member already exists")
                member = TeamMember(id=new_id("m"), name=name, role=role, email=email or "")
                w.members.append(member)
                self._log(w, actor or "", "member.add", f"{name} ({role})")
                w.updated_at = now()
                self._save(workspaces)
                return member
            return None

    def update_member_role(self, workspace_id: str, member_id: str, role: str, actor: str | None = None) -> Optional[TeamMember]:
        if role not in _ROLES:
            raise ValueError(f"role must be one of {', '.join(_ROLES)}")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                self._check_actor(w, actor, ("owner",))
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

    def remove_member(self, workspace_id: str, member_id: str, actor: str | None = None) -> bool:
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                self._check_actor(w, actor, ("owner",))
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
                role = self._role_of(w, author)
                if not role:
                    raise ValueError("author is not a workspace member")
                if role == "viewer":
                    raise PermissionError("viewer cannot submit")
                sub = Submission(
                    id=new_id("sub"),
                    author=author,
                    kind=kind,
                    title=title,
                    content=content or "",
                )
                w.submissions.append(sub)
                self._log(w, author, "submission.create", f"{kind}: {title}")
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
                role = self._role_of(w, reviewer)
                if not role:
                    raise ValueError("reviewer is not a workspace member")
                if role != "owner":
                    raise PermissionError("only owner can review submissions")
                for s in w.submissions:
                    if s.id != submission_id:
                        continue
                    s.status = decision
                    s.reviewer = reviewer
                    s.note = note or ""
                    s.updated_at = now()
                    self._log(w, reviewer, f"submission.{decision}", f"{s.title}: {note or ''}")
                    w.updated_at = now()
                    self._save(workspaces)
                    self._record("✓" if decision == "accepted" else "!", "team", w.id)
                    return s
            return None

    def link_resource(self, workspace_id: str, kind: str, ref: str, actor: str | None = None) -> Optional[TeamWorkspace]:
        if kind not in ("board", "report", "semantic"):
            raise ValueError("kind must be board, report or semantic")
        ref = (ref or "").strip()
        if not ref:
            raise ValueError("ref is required")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                self._check_actor(w, actor, ("owner", "editor"))
                field = {"board": "linked_boards", "report": "linked_reports", "semantic": "linked_semantic"}[kind]
                values = list(getattr(w, field))
                if ref not in values:
                    values.append(ref)
                setattr(w, field, values)
                self._log(w, actor or "", "link.add", f"{kind}: {ref}")
                w.updated_at = now()
                self._save(workspaces)
                return w
            return None

    def add_comment(
        self,
        workspace_id: str,
        submission_id: str,
        author: str,
        text: str,
    ) -> Optional[SubmissionComment]:
        author = (author or "").strip()
        text = (text or "").strip()
        if not author or not text:
            raise ValueError("author and text are required")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                if not self._role_of(w, author):
                    raise ValueError("author is not a workspace member")
                for s in w.submissions:
                    if s.id != submission_id:
                        continue
                    comment = SubmissionComment(id=new_id("cmt"), author=author, text=text[:2000])
                    s.comments.append(comment)
                    s.updated_at = now()
                    self._log(w, author, "comment.add", f"{s.title}: {text[:120]}")
                    w.updated_at = now()
                    self._save(workspaces)
                    return comment
            return None

    def assign_submission(
        self,
        workspace_id: str,
        submission_id: str,
        assignee: str,
        actor: str | None = None,
        due_at: float = 0.0,
    ) -> Optional[Submission]:
        assignee = (assignee or "").strip()
        if not assignee:
            raise ValueError("assignee is required")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                self._check_actor(w, actor, ("owner", "editor"))
                if not self._role_of(w, assignee):
                    raise ValueError("assignee is not a workspace member")
                for s in w.submissions:
                    if s.id != submission_id:
                        continue
                    s.assignee = assignee
                    if due_at:
                        s.due_at = float(due_at)
                    s.updated_at = now()
                    self._log(w, actor or assignee, "submission.assign", f"{s.title} -> {assignee}")
                    w.updated_at = now()
                    self._save(workspaces)
                    return s
            return None

    def heartbeat(self, workspace_id: str, member: str, ts: float | None = None) -> Optional[dict[str, float]]:
        member = (member or "").strip()
        if not member:
            raise ValueError("member is required")
        with self._lock:
            workspaces = self._load()
            for w in workspaces:
                if w.id != workspace_id and w.name != workspace_id:
                    continue
                if not self._role_of(w, member):
                    raise ValueError("member is not in workspace")
                w.presence[member] = float(ts if ts is not None else now())
                w.updated_at = now()
                self._save(workspaces)
                return dict(w.presence)
            return None

    def activity(self, workspace_id: str, limit: int = 50) -> list[TeamActivity]:
        workspace = self.get_workspace(workspace_id)
        if workspace is None:
            return []
        return list(workspace.activities[-max(1, min(200, int(limit or 50))):])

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
    "SubmissionComment",
    "TeamActivity",
    "TeamMember",
    "TeamStore",
    "TeamWorkspace",
    "get_service",
    "set_service",
]
