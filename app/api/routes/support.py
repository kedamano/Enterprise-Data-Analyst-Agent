"""Zero-permission support bot API."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.support.support_bot import get_service

router = APIRouter(prefix="/support", tags=["support"])


class MessageIn(BaseModel):
    text: str = Field(..., min_length=1)


class EvidenceIn(BaseModel):
    kind: str
    preview: str = ""


@router.post("/sessions", status_code=201)
def start_session():
    return {"session": get_service().start().model_dump()}


@router.get("/sessions/{session_id}")
def get_session(session_id: str):
    session = get_service().get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="support session not found")
    return {"session": session.model_dump()}


@router.post("/sessions/{session_id}/messages")
def send_message(session_id: str, body: MessageIn):
    try:
        session = get_service().send(session_id, body.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if session is None:
        raise HTTPException(status_code=404, detail="support session not found")
    return {"session": session.model_dump()}


@router.post("/sessions/{session_id}/evidence", status_code=201)
def add_evidence(session_id: str, body: EvidenceIn):
    try:
        ev = get_service().add_evidence(session_id, body.kind, body.preview)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if ev is None:
        raise HTTPException(status_code=404, detail="support session not found")
    return {"evidence": ev.model_dump()}


@router.post("/sessions/{session_id}/evidence/{evidence_id}/confirm")
def confirm_evidence(session_id: str, evidence_id: str):
    ev = get_service().confirm_evidence(session_id, evidence_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="evidence not found")
    return {"evidence": ev.model_dump()}


@router.delete("/sessions/{session_id}")
def close_session(session_id: str):
    if not get_service().close(session_id):
        raise HTTPException(status_code=404, detail="support session not found")
    return {"ok": True}
