"""Semantic governance API — metric catalog, approval, lineage, conflicts."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor, scope_tenant, tenant_of
from ...core.security.auth import Principal, current_principal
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


class RollbackBody(BaseModel):
    version: str = Field(..., min_length=1)


@router.get("/stats")
def stats(principal: Principal = Depends(current_principal)):
    return get_service().stats(tenant=scope_tenant(principal))


@router.get("/metrics")
def list_metrics(status: str | None = Query(default=None), principal: Principal = Depends(current_principal)):
    return {"metrics": [m.model_dump() for m in get_service().list_metrics(status=status, tenant=scope_tenant(principal))]}


@router.post("/metrics", status_code=201)
def upsert_metric(body: MetricBody, principal: Principal = Depends(current_principal)):
    require_editor(principal, "semantic.upsert")
    try:
        record = get_service().upsert(body.model_dump(), actor=principal.user_id, tenant=tenant_of(principal))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "semantic.upsert", "ALLOW", record.metric)
    return {"metric": record.model_dump()}


@router.get("/metrics/{metric}")
def get_metric(metric: str, principal: Principal = Depends(current_principal)):
    record = get_service().get(metric, tenant=scope_tenant(principal))
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    return {"metric": record.model_dump()}


@router.post("/metrics/{metric}/submit")
def submit_metric(metric: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "semantic.submit")
    svc = get_service()
    if svc.get(metric, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="metric not found")
    record = svc.submit(metric)
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    audit_action(principal, "semantic.submit", "ALLOW", metric)
    return {"metric": record.model_dump()}


@router.post("/metrics/{metric}/approve")
def approve_metric(metric: str, body: ReviewBody | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "semantic.approve")
    body = body or ReviewBody()
    svc = get_service()
    if svc.get(metric, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="metric not found")
    record = svc.approve(metric, reviewer=body.reviewer or principal.user_id, note=body.note)
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    audit_action(principal, "semantic.approve", "ALLOW", metric)
    return {"metric": record.model_dump()}


@router.post("/metrics/{metric}/reject")
def reject_metric(metric: str, body: ReviewBody | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "semantic.reject")
    body = body or ReviewBody()
    svc = get_service()
    if svc.get(metric, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="metric not found")
    record = svc.reject(metric, reviewer=body.reviewer or principal.user_id, note=body.note)
    if record is None:
        raise HTTPException(status_code=404, detail="metric not found")
    audit_action(principal, "semantic.reject", "ALLOW", metric)
    return {"metric": record.model_dump()}


@router.delete("/metrics/{metric}")
def delete_metric(metric: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "semantic.delete")
    svc = get_service()
    if svc.get(metric, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="metric not found")
    if not svc.delete(metric):
        raise HTTPException(status_code=404, detail="metric not found")
    audit_action(principal, "semantic.delete", "ALLOW", metric)
    return {"ok": True}


@router.get("/conflicts")
def conflicts(principal: Principal = Depends(current_principal)):
    return {"conflicts": get_service().detect_conflicts(tenant=scope_tenant(principal))}


@router.get("/lineage/{metric}")
def lineage(metric: str, principal: Principal = Depends(current_principal)):
    return get_service().lineage(metric)


@router.post("/metrics/{metric}/validate")
def validate_metric(metric: str, principal: Principal = Depends(current_principal)):
    svc = get_service()
    if svc.get(metric, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="metric not found")
    return svc.validate(metric)


@router.get("/metrics/{metric}/history")
def metric_history(metric: str, principal: Principal = Depends(current_principal)):
    svc = get_service()
    if svc.get(metric, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="metric not found")
    return {"metric": metric, "history": svc.history(metric)}


@router.post("/metrics/{metric}/rollback")
def rollback_metric(metric: str, body: RollbackBody, principal: Principal = Depends(current_principal)):
    require_editor(principal, "semantic.rollback")
    svc = get_service()
    if svc.get(metric, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="metric not found")
    record = svc.rollback(metric, body.version, actor=principal.user_id)
    if record is None:
        raise HTTPException(status_code=404, detail="version not found")
    audit_action(principal, "semantic.rollback", "ALLOW", f"{metric}@{body.version}")
    return {"metric": record.model_dump()}


@router.get("/metrics/{metric}/impact")
def metric_impact(metric: str, principal: Principal = Depends(current_principal)):
    return get_service().impact(metric)


@router.get("/export")
def export_pack(principal: Principal = Depends(current_principal)):
    return get_service().export_pack(tenant=scope_tenant(principal))


@router.post("/import")
def import_pack(body: ImportBody, principal: Principal = Depends(current_principal)):
    require_editor(principal, "semantic.import")
    try:
        result = get_service().import_pack({"metrics": body.metrics}, actor=principal.user_id, tenant=tenant_of(principal))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "semantic.import", "ALLOW", str(result.get("imported", 0)))
    return result
