"""Team workspace API — members and submission protocol."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...core.alma.rbac import tenant_of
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
def update_workspace(workspace_id: str, body: WorkspaceUpdate):
    workspace = get_service().update_workspace(workspace_id, **body.model_dump(exclude_none=True))
    if workspace is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"workspace": workspace.model_dump()}


@router.delete("/workspaces/{workspace_id}")
def delete_workspace(workspace_id: str):
    if not get_service().delete_workspace(workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"ok": True}


@router.post("/workspaces/{workspace_id}/members", status_code=201)
def add_member(workspace_id: str, body: MemberCreate, principal: Principal = Depends(current_principal)):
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
    return {"member": member.model_dump()}


@router.patch("/workspaces/{workspace_id}/members/{member_id}")
def update_member(workspace_id: str, member_id: str, body: MemberUpdate, principal: Principal = Depends(current_principal)):
    try:
        member = get_service().update_member_role(workspace_id, member_id, body.role, actor=principal.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if member is None:
        raise HTTPException(status_code=404, detail="member not found")
    return {"member": member.model_dump()}


@router.delete("/workspaces/{workspace_id}/members/{member_id}")
def remove_member(workspace_id: str, member_id: str, principal: Principal = Depends(current_principal)):
    try:
        ok = get_service().remove_member(workspace_id, member_id, actor=principal.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="member not found")
    return {"ok": True}


@router.post("/workspaces/{workspace_id}/submissions", status_code=201)
def submit(workspace_id: str, body: SubmissionCreate):
    try:
        sub = get_service().submit(workspace_id, body.author, body.kind, body.title, body.content)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if sub is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"submission": sub.model_dump()}


@router.patch("/workspaces/{workspace_id}/submissions/{submission_id}")
def review_submission(workspace_id: str, submission_id: str, body: SubmissionReview):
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
    return {"submission": sub.model_dump()}


@router.post("/workspaces/{workspace_id}/links")
def link_resource(workspace_id: str, body: LinkRequest, principal: Principal = Depends(current_principal)):
    try:
        workspace = get_service().link_resource(workspace_id, body.kind, body.ref, actor=principal.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if workspace is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"workspace": workspace.model_dump()}
