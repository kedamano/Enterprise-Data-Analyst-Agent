"""Lead API — an analysis supervisor that splits a goal into board cards."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.lead.lead_service import get_service

router = APIRouter(prefix="/leads", tags=["leads"])


class LeadCreate(BaseModel):
    title: str = ""
    goal: str = Field(..., min_length=1)
    parallel: int = 2
    auto_run: bool = False
    review_mode: str = "final"
    formation: str = "pincer"


class LeadAnswer(BaseModel):
    answer: str = Field(..., min_length=1)


@router.get("")
def list_leads():
    return {"leads": [x.model_dump() for x in get_service().list_leads()]}


@router.post("", status_code=201)
def create_lead(body: LeadCreate):
    try:
        lead = get_service().create_lead(
            body.title,
            body.goal,
            parallel=body.parallel,
            auto_run=body.auto_run,
            review_mode=body.review_mode,
            formation=body.formation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"lead": lead.model_dump()}


@router.get("/{lead_id}")
def get_lead(lead_id: str):
    lead = get_service().get_lead(lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    return {"lead": lead.model_dump()}


@router.post("/{lead_id}/threads/{card_id}/answer")
def answer_thread(lead_id: str, card_id: str, body: LeadAnswer):
    try:
        lead = get_service().answer_thread(lead_id, card_id, body.answer)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    return {"lead": lead.model_dump()}


@router.post("/{lead_id}/threads/{card_id}/run")
def run_thread(lead_id: str, card_id: str, wait: bool = Query(default=False)):
    lead = get_service().run_thread(lead_id, card_id, wait=wait)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    return {"lead": lead.model_dump()}


@router.delete("/{lead_id}")
def delete_lead(lead_id: str):
    if not get_service().delete_lead(lead_id):
        raise HTTPException(status_code=404, detail="lead not found")
    return {"ok": True}
