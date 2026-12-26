"""Rearview API — local footprint ledger with public-only export."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.rearview.ledger import get_service

router = APIRouter(prefix="/rearview", tags=["rearview"])


class RecordRequest(BaseModel):
    chain: list[str] = Field(..., min_length=1)
    mark: str = "?"
    kind: str = "turn"
    thread_id: str = ""
    session_id: str = ""


@router.get("/footprints")
def list_footprints(
    limit: int = Query(default=100, ge=1, le=1000),
    mark: str | None = Query(default=None),
    kind: str | None = Query(default=None),
):
    rows = get_service().list(limit=limit, mark=mark, kind=kind)
    return {"footprints": [r.model_dump() for r in rows]}


@router.get("/stats")
def stats():
    return get_service().stats()


@router.post("/record", status_code=201)
def record(body: RecordRequest):
    fp = get_service().record(
        chain=body.chain,
        mark=body.mark,
        kind=body.kind,
        thread_id=body.thread_id,
        session_id=body.session_id,
    )
    if fp is None:
        raise HTTPException(status_code=400, detail="invalid waypoint or mark")
    return {"footprint": fp.model_dump()}


@router.get("/export")
def export_public(limit: int = Query(default=1000, ge=1, le=100000)):
    rows = get_service().export_public(limit=limit)
    return {"rows": rows, "count": len(rows)}


@router.post("/freeze")
def freeze():
    return get_service().freeze()
