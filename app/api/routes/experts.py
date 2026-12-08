"""EXPERT/01: read-only roster endpoint for the frontend expert selector.

The roster is built-in (no file/DB/network dependency) and is not gated by
skills_enabled -- it is a separate concern. Read-only by design: experts are
curated in code, so there is no CRUD surface to get wrong.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ...core.agents.data_analyst.experts import list_experts

router = APIRouter(prefix="/experts", tags=["experts"])


@router.get("")
def list_roster() -> dict[str, Any]:
    """List built-in experts (no guidance body -- enough for a selector)."""
    experts = list_experts()
    return {"experts": experts, "total": len(experts)}
