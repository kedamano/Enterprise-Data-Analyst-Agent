"""Semantic governance API — metric catalog, approval, lineage, conflicts."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.semantic_governance.governance import get_service

router = APIRouter(prefix="/semantic-governance", tags=["semantic-governance"])


class MetricBody(BaseModel):
    metric: str = Field(..., min_length=1)
    display_name: str = Field(..., min_length=1)
    description: str = ""
    sql_template: str = Field(..., min_length=1)
    parameters: list[dict[str, Any]] = Field(default_factory=list)
    allowed_dimensions: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)
    join_keys: list[dict[str, str]] = Field(default_factory=list)
    grain: str = ""
    unit: str = ""
    period_type: str = ""
    owner: str = ""
    version: str = "1.0"
    status: str = "draft"
    lineage: list[dict[str, str]] = Field(default_factory=list)
    review_note: str = ""


class ReviewBody(BaseModel):
    reviewer: str = ""
    note: str = ""


class ImportBody(BaseModel):
    metrics: list[dict[str, Any]] = Field(default_factory=list)


@router.get("/stats")
def stats():
    return get_service().stats()


@router.get("/metrics")
def list_metrics(status: str | None = Query(default=None)):
    return {"metrics": [m.model_dump() for m in get_service().list_metrics(status=status)]}


@router.post("/metrics", status_code=201)
def upsert_metric(body: MetricBody):
    try:
        record = get_service().upsert(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"metric": record.model_dump()}


@router.get("/metrics/{metric}")
def get_metric(metric: str):
    record = get_service().get(metric)
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    return {"metric": record.model_dump()}


@router.post("/metrics/{metric}/submit")
def submit_metric(metric: str):
    record = get_service().submit(metric)
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    return {"metric": record.model_dump()}


@router.post("/metrics/{metric}/approve")
def approve_metric(metric: str, body: ReviewBody | None = None):
    body = body or ReviewBody()
    record = get_service().approve(metric, reviewer=body.reviewer, note=body.note)
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    return {"metric": record.model_dump()}


@router.post("/metrics/{metric}/reject")
def reject_metric(metric: str, body: ReviewBody | None = None):
    body = body or ReviewBody()
    record = get_service().reject(metric, reviewer=body.reviewer, note=body.note)
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    return {"metric": record.model_dump()}


@router.delete("/metrics/{metric}")
def delete_metric(metric: str):
    if not get_service().delete(metric):
        raise HTTPException(status_code=404, detail="metric not found")
    return {"ok": True}


@router.get("/conflicts")
def conflicts():
    return {"conflicts": get_service().detect_conflicts()}


@router.get("/lineage/{metric}")
def lineage(metric: str):
    return get_service().lineage(metric)


@router.get("/export")
def export_pack():
    return get_service().export_pack()


@router.post("/import")
def import_pack(body: ImportBody):
    try:
        return get_service().import_pack({"metrics": body.metrics})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
