"""Online quality loop API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor, scope_tenant, tenant_of
from ...core.quality.loop import get_service
from ...core.security.auth import Principal, current_principal

router = APIRouter(prefix="/quality", tags=["quality"])


class CaseIn(BaseModel):
    session_id: str = ""
    source: str = "manual"
    rating: int = -1
    comment: str = ""
    correction: str = ""
    report_snippet: str = ""


class ResolveIn(BaseModel):
    note: str = ""


@router.get("/stats")
def stats(principal: Principal = Depends(current_principal)):
    return get_service().stats(tenant=scope_tenant(principal))


@router.post("/sync")
def sync(principal: Principal = Depends(current_principal)):
    require_editor(principal, "quality.sync")
    result = get_service().sync_from_feedback()
    audit_action(principal, "quality.sync", "ALLOW", str(result.get("synced", 0)))
    return result


@router.get("/cases")
def list_cases(status: str | None = Query(default=None), principal: Principal = Depends(current_principal)):
    return {"cases": [c.model_dump() for c in get_service().list_cases(status=status, tenant=scope_tenant(principal))]}


@router.post("/cases", status_code=201)
def add_case(body: CaseIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "quality.case.add")
    case = get_service().add_case(body.model_dump(), tenant=tenant_of(principal))
    audit_action(principal, "quality.case.add", "ALLOW", case.id)
    return {"case": case.model_dump()}


@router.post("/cases/{case_id}/resolve")
def resolve_case(case_id: str, body: ResolveIn | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "quality.case.resolve")
    svc = get_service()
    tenant = scope_tenant(principal)
    if tenant and not any(c.id == case_id for c in svc.list_cases(tenant=tenant)):
        raise HTTPException(status_code=404, detail="case not found")
    case = svc.resolve_case(case_id, note=body.note if body else "")
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    audit_action(principal, "quality.case.resolve", "ALLOW", case_id)
    return {"case": case.model_dump()}


@router.get("/eval-set")
def eval_set(principal: Principal = Depends(current_principal)):
    rows = get_service().build_eval_set(tenant=scope_tenant(principal))
    return {"total": len(rows), "cases": rows}


@router.post("/regression")
def regression(threshold: float = Query(default=0.8, ge=0.0, le=1.0), principal: Principal = Depends(current_principal)):
    return get_service().run_regression(threshold=threshold, tenant=scope_tenant(principal))


@router.post("/regression/eval")
def regression_eval(
    mode: str = Query(default="mock"),
    threshold: float = Query(default=0.8, ge=0.0, le=1.0),
    ids: str | None = Query(default=None),
    principal: Principal = Depends(current_principal),
):
    require_editor(principal, "quality.regression.eval")
    id_list = [x.strip() for x in ids.split(",") if x.strip()] if ids else None
    result = get_service().run_eval_regression(mode=mode, ids=id_list, threshold=threshold, tenant=scope_tenant(principal))
    audit_action(principal, "quality.regression.eval", "ALLOW", f"{result.get('pass_rate')}")
    return result


@router.post("/eval-set/export")
def export_eval_set(principal: Principal = Depends(current_principal)):
    require_editor(principal, "quality.eval_set.export")
    result = get_service().export_eval_set(tenant=scope_tenant(principal))
    audit_action(principal, "quality.eval_set.export", "ALLOW", str(result.get("count", 0)))
    return result
