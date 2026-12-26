"""Performance baseline API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ...core.alma.observability import reset as reset_observability
from ...core.alma.observability import snapshot as observability_snapshot
from ...core.alma.rbac import audit_action, require_admin
from ...core.perf.baseline import run_baseline
from ...core.security.auth import Principal, current_principal

router = APIRouter(prefix="/perf", tags=["perf"])


@router.get("/baseline")
def baseline(iterations: int = Query(default=3, ge=1, le=20)):
    return run_baseline(iterations=iterations)


@router.get("/observability")
def observability():
    return observability_snapshot()


@router.post("/observability/reset")
def reset_obs(principal: Principal = Depends(current_principal)):
    require_admin(principal, "perf.observability.reset")
    reset_observability()
    audit_action(principal, "perf.observability.reset", "ALLOW")
    return {"ok": True}
