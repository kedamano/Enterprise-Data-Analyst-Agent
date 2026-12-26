"""Zero-permission support bot API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor
from ...core.security.auth import Principal, current_principal
from ...core.support.support_bot import get_service

router = APIRouter(prefix="/support", tags=["support"])


class MessageIn(BaseModel):
    text: str = Field(..., min_length=1)


class EvidenceIn(BaseModel):
    kind: str
    preview: str = ""


@router.post("/sessions", status_code=201)
def start_session(principal: Principal = Depends(current_principal)):
    require_editor(principal, "support.session.start")
    session = get_service().start()
    audit_action(principal, "support.session.start", "ALLOW", session.id)
    return {"session": session.model_dump()}


@router.get("/sessions/{session_id}")
def get_session(session_id: str):
    session = get_service().get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="support session not found")
    return {"session": session.model_dump()}


@router.post("/sessions/{session_id}/messages")
def send_message(session_id: str, body: MessageIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "support.message")
    try:
        session = get_service().send(session_id, body.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if session is None:
        raise HTTPException(status_code=404, detail="support session not found")
    audit_action(principal, "support.message", "ALLOW", session_id)
    return {"session": session.model_dump()}


@router.post("/sessions/{session_id}/evidence", status_code=201)
def add_evidence(session_id: str, body: EvidenceIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "support.evidence.add")
    try:
        ev = get_service().add_evidence(session_id, body.kind, body.preview)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if ev is None:
        raise HTTPException(status_code=404, detail="support session not found")
    audit_action(principal, "support.evidence.add", "ALLOW", session_id)
    return {"evidence": ev.model_dump()}


@router.post("/sessions/{session_id}/evidence/{evidence_id}/confirm")
def confirm_evidence(session_id: str, evidence_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "support.evidence.confirm")
    ev = get_service().confirm_evidence(session_id, evidence_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="evidence not found")
    audit_action(principal, "support.evidence.confirm", "ALLOW", session_id)
    return {"evidence": ev.model_dump()}


@router.delete("/sessions/{session_id}")
def close_session(session_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "support.session.close")
    if not get_service().close(session_id):
        raise HTTPException(status_code=404, detail="support session not found")
    audit_action(principal, "support.session.close", "ALLOW", session_id)
    return {"ok": True}
