"""Team workspace API — members and submission protocol."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor, scope_tenant, tenant_of
from ...core.security.auth import Principal, current_principal
from ...core.team.workspace import get_service

router = APIRouter(prefix="/team", tags=["team"])


class WorkspaceCreate(BaseModel):
    name: str = Field(..., min_length=1)
    owner: str = "owner"
    description: str = ""


class WorkspaceUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


class MemberCreate(BaseModel):
    name: str = Field(..., min_length=1)
    role: str = "editor"
    email: str = ""


class MemberUpdate(BaseModel):
    role: str


class SubmissionCreate(BaseModel):
    author: str = Field(..., min_length=1)
    kind: str = "analysis"
    title: str = Field(..., min_length=1)
    content: str = ""


class SubmissionReview(BaseModel):
    reviewer: str = Field(..., min_length=1)
    decision: str
    note: str = ""


class LinkRequest(BaseModel):
    kind: str
    ref: str = Field(..., min_length=1)


class CommentCreate(BaseModel):
    author: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)


class AssignRequest(BaseModel):
    assignee: str = Field(..., min_length=1)
    actor: str = ""
    due_at: float = 0.0


class HeartbeatRequest(BaseModel):
    member: str = Field(..., min_length=1)
    ts: float | None = None


@router.get("/workspaces")
def list_workspaces(principal: Principal = Depends(current_principal)):
    return {"workspaces": [w.model_dump() for w in get_service().list_workspaces(tenant=tenant_of(principal))]}


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceCreate, principal: Principal = Depends(current_principal)):
    try:
        workspace = get_service().create_workspace(
            body.name,
            owner=body.owner,
            description=body.description,
            tenant=tenant_of(principal),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace": workspace.model_dump()}


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: str, principal: Principal = Depends(current_principal)):
    workspace = get_service().get_workspace(workspace_id, tenant=tenant_of(principal))
    if workspace is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"workspace": workspace.model_dump()}


@router.patch("/workspaces/{workspace_id}")
def update_workspace(workspace_id: str, body: WorkspaceUpdate, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.workspace.update")
    svc = get_service()
    if svc.get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    workspace = svc.update_workspace(workspace_id, **body.model_dump(exclude_none=True))
    if workspace is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    audit_action(principal, "team.workspace.update", "ALLOW", workspace_id)
    return {"workspace": workspace.model_dump()}


@router.delete("/workspaces/{workspace_id}")
def delete_workspace(workspace_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.workspace.delete")
    svc = get_service()
    if svc.get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    if not svc.delete_workspace(workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    audit_action(principal, "team.workspace.delete", "ALLOW", workspace_id)
    return {"ok": True}


@router.post("/workspaces/{workspace_id}/members", status_code=201)
def add_member(workspace_id: str, body: MemberCreate, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.member.add")
    if get_service().get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        member = get_service().add_member(
            workspace_id, body.name, role=body.role, email=body.email, actor=principal.user_id
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if member is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    audit_action(principal, "team.member.add", "ALLOW", workspace_id)
    return {"member": member.model_dump()}


@router.patch("/workspaces/{workspace_id}/members/{member_id}")
def update_member(workspace_id: str, member_id: str, body: MemberUpdate, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.member.update")
    if get_service().get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        member = get_service().update_member_role(workspace_id, member_id, body.role, actor=principal.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if member is None:
        raise HTTPException(status_code=404, detail="member not found")
    audit_action(principal, "team.member.update", "ALLOW", workspace_id)
    return {"member": member.model_dump()}


@router.delete("/workspaces/{workspace_id}/members/{member_id}")
def remove_member(workspace_id: str, member_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.member.remove")
    if get_service().get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        ok = get_service().remove_member(workspace_id, member_id, actor=principal.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="member not found")
    audit_action(principal, "team.member.remove", "ALLOW", workspace_id)
    return {"ok": True}


@router.post("/workspaces/{workspace_id}/submissions", status_code=201)
def submit(workspace_id: str, body: SubmissionCreate, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.submit")
    if get_service().get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        sub = get_service().submit(workspace_id, body.author, body.kind, body.title, body.content)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if sub is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    audit_action(principal, "team.submit", "ALLOW", workspace_id)
    return {"submission": sub.model_dump()}


@router.patch("/workspaces/{workspace_id}/submissions/{submission_id}")
def review_submission(workspace_id: str, submission_id: str, body: SubmissionReview, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.review")
    if get_service().get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        sub = get_service().review_submission(
            workspace_id, submission_id, body.reviewer, body.decision, body.note
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if sub is None:
        raise HTTPException(status_code=404, detail="submission not found")
    audit_action(principal, "team.review", "ALLOW", workspace_id)
    return {"submission": sub.model_dump()}


@router.get("/workspaces/{workspace_id}/stream")
async def stream_workspace(
    workspace_id: str,
    max_events: int = Query(default=0, ge=0),
    interval: float = Query(default=0.5, ge=0.05, le=5.0),
    principal: Principal = Depends(current_principal),
):
    svc = get_service()
    if svc.get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")

    async def gen():
        sent = 0
        while max_events == 0 or sent < max_events:
            workspace = svc.get_workspace(workspace_id, tenant=scope_tenant(principal))
            if workspace is None:
                yield "event: close\ndata: {}\n\n"
                break
            payload = {"workspace": workspace.model_dump(), "activity": [a.model_dump() for a in workspace.activities[-20:]]}
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            sent += 1
            await asyncio.sleep(interval)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/workspaces/{workspace_id}/activity")
def workspace_activity(workspace_id: str, limit: int = Query(default=50, ge=1, le=200), principal: Principal = Depends(current_principal)):
    svc = get_service()
    if svc.get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"activity": [a.model_dump() for a in svc.activity(workspace_id, limit=limit)]}


@router.post("/workspaces/{workspace_id}/submissions/{submission_id}/comments", status_code=201)
def add_comment(workspace_id: str, submission_id: str, body: CommentCreate, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.comment.add")
    svc = get_service()
    if svc.get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        comment = svc.add_comment(workspace_id, submission_id, body.author, body.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if comment is None:
        raise HTTPException(status_code=404, detail="submission not found")
    audit_action(principal, "team.comment.add", "ALLOW", submission_id)
    return {"comment": comment.model_dump()}


@router.post("/workspaces/{workspace_id}/submissions/{submission_id}/assign")
def assign_submission(workspace_id: str, submission_id: str, body: AssignRequest, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.submission.assign")
    svc = get_service()
    if svc.get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        sub = svc.assign_submission(workspace_id, submission_id, body.assignee, actor=body.actor or principal.user_id, due_at=body.due_at)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if sub is None:
        raise HTTPException(status_code=404, detail="submission not found")
    audit_action(principal, "team.submission.assign", "ALLOW", submission_id)
    return {"submission": sub.model_dump()}


@router.post("/workspaces/{workspace_id}/heartbeat")
def heartbeat(workspace_id: str, body: HeartbeatRequest, principal: Principal = Depends(current_principal)):
    svc = get_service()
    if svc.get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        presence = svc.heartbeat(workspace_id, body.member, ts=body.ts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if presence is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"presence": presence}


@router.post("/workspaces/{workspace_id}/links")
def link_resource(workspace_id: str, body: LinkRequest, principal: Principal = Depends(current_principal)):
    require_editor(principal, "team.link")
    if get_service().get_workspace(workspace_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        workspace = get_service().link_resource(workspace_id, body.kind, body.ref, actor=principal.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if workspace is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    audit_action(principal, "team.link", "ALLOW", workspace_id)
    return {"workspace": workspace.model_dump()}
