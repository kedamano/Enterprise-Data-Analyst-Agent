"""Performance baseline API."""
from __future__ import annotations

from fastapi import APIRouter, Query

from ...core.alma.observability import reset as reset_observability
from ...core.alma.observability import snapshot as observability_snapshot
from ...core.perf.baseline import run_baseline

router = APIRouter(prefix="/perf", tags=["perf"])


@router.get("/baseline")
def baseline(iterations: int = Query(default=3, ge=1, le=20)):
    return run_baseline(iterations=iterations)


@router.get("/observability")
def observability():
    return observability_snapshot()


@router.post("/observability/reset")
def reset_obs():
    reset_observability()
    return {"ok": True}
