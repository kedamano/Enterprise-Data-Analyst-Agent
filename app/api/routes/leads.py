"""Lead API — an analysis supervisor that splits a goal into board cards."""
from __future__ import annotations

import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor, scope_tenant, tenant_of
from ...core.lead.lead_service import get_service
from ...core.security.auth import Principal, current_principal

router = APIRouter(prefix="/leads", tags=["leads"])


class LeadCreate(BaseModel):
    title: str = ""
    goal: str = Field(..., min_length=1)
    parallel: int = 2
    auto_run: bool = False
    review_mode: str = "final"
    formation: str = "pincer"
    use_llm: bool = True
    confirm: bool = False


class LeadAnswer(BaseModel):
    answer: str = Field(..., min_length=1)


class LeadConfirm(BaseModel):
    items: list[str] | None = None


def _lead_or_404(svc, lead_id: str, principal: Principal):
    lead = svc.get_lead(lead_id, tenant=scope_tenant(principal))
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    return lead


@router.get("")
def list_leads(principal: Principal = Depends(current_principal)):
    return {"leads": [x.model_dump() for x in get_service().list_leads(tenant=scope_tenant(principal))]}


@router.post("", status_code=201)
def create_lead(body: LeadCreate, principal: Principal = Depends(current_principal)):
    require_editor(principal, "leads.create")
    try:
        lead = get_service().create_lead(
            body.title,
            body.goal,
            parallel=body.parallel,
            auto_run=body.auto_run,
            review_mode=body.review_mode,
            formation=body.formation,
            use_llm=body.use_llm,
            confirm=body.confirm,
            tenant=tenant_of(principal),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "leads.create", "ALLOW", lead.id)
    return {"lead": lead.model_dump()}


@router.get("/{lead_id}/stream")
async def stream_lead(lead_id: str, max_events: int = Query(default=0, ge=0), interval: float = Query(default=0.5, ge=0.05, le=5.0), principal: Principal = Depends(current_principal)):
    svc = get_service()
    if svc.get_lead(lead_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="lead not found")

    async def gen():
        sent = 0
        while max_events == 0 or sent < max_events:
            lead = svc.get_lead(lead_id, tenant=scope_tenant(principal))
            if lead is None:
                yield "event: close\ndata: {}\n\n"
                break
            yield f"data: {json.dumps({'lead': lead.model_dump()}, ensure_ascii=False)}\n\n"
            sent += 1
            await asyncio.sleep(interval)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{lead_id}")
def get_lead(lead_id: str, principal: Principal = Depends(current_principal)):
    lead = _lead_or_404(get_service(), lead_id, principal)
    return {"lead": lead.model_dump()}


@router.post("/{lead_id}/confirm")
def confirm_lead(lead_id: str, body: LeadConfirm | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "leads.confirm")
    svc = get_service()
    _lead_or_404(svc, lead_id, principal)
    try:
        lead = svc.confirm_lead(lead_id, body.items if body else None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    audit_action(principal, "leads.confirm", "ALLOW", lead_id)
    return {"lead": lead.model_dump()}


@router.post("/{lead_id}/threads/{card_id}/answer")
def answer_thread(lead_id: str, card_id: str, body: LeadAnswer, principal: Principal = Depends(current_principal)):
    require_editor(principal, "leads.answer")
    svc = get_service()
    _lead_or_404(svc, lead_id, principal)
    try:
        lead = svc.answer_thread(lead_id, card_id, body.answer)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    audit_action(principal, "leads.answer", "ALLOW", lead_id)
    return {"lead": lead.model_dump()}


@router.post("/{lead_id}/threads/{card_id}/run")
def run_thread(lead_id: str, card_id: str, wait: bool = Query(default=False), principal: Principal = Depends(current_principal)):
    require_editor(principal, "leads.run")
    svc = get_service()
    _lead_or_404(svc, lead_id, principal)
    lead = svc.run_thread(lead_id, card_id, wait=wait)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    audit_action(principal, "leads.run", "ALLOW", lead_id)
    return {"lead": lead.model_dump()}


@router.delete("/{lead_id}")
def delete_lead(lead_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "leads.delete")
    svc = get_service()
    _lead_or_404(svc, lead_id, principal)
    if not svc.delete_lead(lead_id):
        raise HTTPException(status_code=404, detail="lead not found")
    audit_action(principal, "leads.delete", "ALLOW", lead_id)
    return {"ok": True}
