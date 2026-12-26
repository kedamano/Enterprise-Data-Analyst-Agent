"""Team workspace API — members and submission protocol."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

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


@router.get("/workspaces")
def list_workspaces():
    return {"workspaces": [w.model_dump() for w in get_service().list_workspaces()]}


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceCreate):
    try:
        workspace = get_service().create_workspace(body.name, owner=body.owner, description=body.description)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace": workspace.model_dump()}


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: str):
    workspace = get_service().get_workspace(workspace_id)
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
def add_member(workspace_id: str, body: MemberCreate):
    try:
        member = get_service().add_member(workspace_id, body.name, role=body.role, email=body.email)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if member is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return {"member": member.model_dump()}


@router.patch("/workspaces/{workspace_id}/members/{member_id}")
def update_member(workspace_id: str, member_id: str, body: MemberUpdate):
    try:
        member = get_service().update_member_role(workspace_id, member_id, body.role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if member is None:
        raise HTTPException(status_code=404, detail="member not found")
    return {"member": member.model_dump()}


@router.delete("/workspaces/{workspace_id}/members/{member_id}")
def remove_member(workspace_id: str, member_id: str):
    try:
        ok = get_service().remove_member(workspace_id, member_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="member not found")
    return {"ok": True}


@router.post("/workspaces/{workspace_id}/submissions", status_code=201)
def submit(workspace_id: str, body: SubmissionCreate):
    try:
        sub = get_service().submit(workspace_id, body.author, body.kind, body.title, body.content)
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
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if sub is None:
        raise HTTPException(status_code=404, detail="submission not found")
    return {"submission": sub.model_dump()}
