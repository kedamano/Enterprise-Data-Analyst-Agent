"""Rearview API — local footprint ledger with public-only export."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_admin, require_editor, scope_tenant, tenant_of
from ...core.rearview.ledger import get_service
from ...core.security.auth import Principal, current_principal

router = APIRouter(prefix="/rearview", tags=["rearview"])


class RecordRequest(BaseModel):
    chain: list[str] = Field(..., min_length=1)
    mark: str = "?"
    kind: str = "turn"
    thread_id: str = ""
    session_id: str = ""


class PruneRequest(BaseModel):
    keep_days: int | None = None
    max_rows: int | None = None


@router.get("/footprints")
def list_footprints(
    limit: int = Query(default=100, ge=1, le=1000),
    mark: str | None = Query(default=None),
    kind: str | None = Query(default=None),
    waypoint: str | None = Query(default=None),
    principal: Principal = Depends(current_principal),
):
    rows = get_service().list(limit=limit, mark=mark, kind=kind, waypoint=waypoint, tenant=scope_tenant(principal))
    return {"footprints": [r.model_dump() for r in rows]}


@router.get("/stats")
def stats(principal: Principal = Depends(current_principal)):
    return get_service().stats(tenant=scope_tenant(principal))


@router.post("/record", status_code=201)
def record(body: RecordRequest, principal: Principal = Depends(current_principal)):
    require_editor(principal, "rearview.record")
    fp = get_service().record(
        chain=body.chain,
        mark=body.mark,
        kind=body.kind,
        thread_id=body.thread_id,
        session_id=body.session_id,
        tenant=tenant_of(principal),
    )
    if fp is None:
        raise HTTPException(status_code=400, detail="invalid waypoint or mark")
    audit_action(principal, "rearview.record", "ALLOW", fp.id)
    return {"footprint": fp.model_dump()}


@router.get("/export")
def export_public(limit: int = Query(default=1000, ge=1, le=100000), principal: Principal = Depends(current_principal)):
    rows = get_service().export_public(limit=limit)
    return {"rows": rows, "count": len(rows)}


@router.get("/export/download")
def download_public(limit: int = Query(default=100000, ge=1, le=1000000), principal: Principal = Depends(current_principal)):
    text = get_service().export_text(limit=limit)
    return Response(
        text,
        media_type="application/x-ndjson; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="rearview-public.jsonl"'},
    )


@router.post("/freeze")
def freeze(principal: Principal = Depends(current_principal)):
    require_admin(principal, "rearview.freeze")
    result = get_service().freeze()
    audit_action(principal, "rearview.freeze", "ALLOW", result.get("path", ""))
    return result


@router.post("/prune")
def prune(body: PruneRequest, principal: Principal = Depends(current_principal)):
    require_admin(principal, "rearview.prune")
    result = get_service().prune(keep_days=body.keep_days, max_rows=body.max_rows)
    audit_action(principal, "rearview.prune", "ALLOW", str(result.get("removed", 0)))
    return result
