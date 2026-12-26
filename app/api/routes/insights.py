"""Proactive insights API."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.insights.engine import get_service

router = APIRouter(prefix="/insights", tags=["insights"])


class RuleIn(BaseModel):
    id: str = ""
    name: str = Field(..., min_length=1)
    metric: str = Field(..., min_length=1)
    condition: str = "change_pct_gt"
    threshold: float = 10.0
    enabled: bool = True


class SeriesIn(BaseModel):
    series: dict[str, list[float]] = Field(default_factory=dict)


@router.get("/rules")
def list_rules():
    return {"rules": [r.model_dump() for r in get_service().list_rules()]}


@router.post("/rules", status_code=201)
def add_rule(body: RuleIn):
    try:
        rule = get_service().add_rule(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"rule": rule.model_dump()}


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: str):
    if not get_service().delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="rule not found")
    return {"ok": True}


@router.post("/scan")
def scan(body: SeriesIn):
    return {"insights": [i.model_dump() for i in get_service().scan(body.series)]}


@router.get("/list")
def list_insights(status: str | None = None):
    return {"insights": [i.model_dump() for i in get_service().list_insights(status=status)]}


@router.post("/{insight_id}/ack")
def acknowledge(insight_id: str):
    insight = get_service().acknowledge(insight_id)
    if insight is None:
        raise HTTPException(status_code=404, detail="insight not found")
    return {"insight": insight.model_dump()}


@router.get("/digest")
def digest():
    return get_service().digest()


@router.post("/weekly-report")
def weekly_report(body: SeriesIn):
    return get_service().weekly_change_report(body.series)
