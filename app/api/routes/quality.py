"""Online quality loop API."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.quality.loop import get_service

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
def stats():
    return get_service().stats()


@router.post("/sync")
def sync():
    return get_service().sync_from_feedback()


@router.get("/cases")
def list_cases(status: str | None = Query(default=None)):
    return {"cases": [c.model_dump() for c in get_service().list_cases(status=status)]}


@router.post("/cases", status_code=201)
def add_case(body: CaseIn):
    return {"case": get_service().add_case(body.model_dump()).model_dump()}


@router.post("/cases/{case_id}/resolve")
def resolve_case(case_id: str, body: ResolveIn | None = None):
    case = get_service().resolve_case(case_id, note=body.note if body else "")
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    return {"case": case.model_dump()}


@router.get("/eval-set")
def eval_set():
    rows = get_service().build_eval_set()
    return {"total": len(rows), "cases": rows}


@router.post("/regression")
def regression(threshold: float = Query(default=0.8, ge=0.0, le=1.0)):
    return get_service().run_regression(threshold=threshold)
