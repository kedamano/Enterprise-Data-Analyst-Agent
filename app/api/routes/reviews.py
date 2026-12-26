"""Reviewer API — independent quality gate for analysis cards."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ...core.alma.rbac import audit_action, require_editor, scope_tenant
from ...core.reviewer.reviewer import get_service, review_card
from ...core.security.auth import Principal, current_principal

router = APIRouter(prefix="/reviews", tags=["reviews"])


class ReviewRequest(BaseModel):
    enforce: bool = True


@router.get("")
def list_reviews(card_id: str | None = Query(default=None), limit: int = Query(default=100), principal: Principal = Depends(current_principal)):
    return {"reviews": [r.model_dump() for r in get_service().list(card_id=card_id, limit=limit, tenant=scope_tenant(principal))]}


@router.get("/stats")
def review_stats(principal: Principal = Depends(current_principal)):
    return get_service().stats(tenant=scope_tenant(principal))


@router.get("/cards/{card_id}")
def latest_review(card_id: str, principal: Principal = Depends(current_principal)):
    review = get_service().latest(card_id)
    if review is None:
        raise HTTPException(status_code=404, detail="review not found")
    return {"review": review.model_dump()}


@router.post("/cards/{card_id}")
def run_review(card_id: str, body: ReviewRequest | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reviews.run")
    result = review_card(card_id, enforce=body.enforce if body else True)
    if result is None:
        raise HTTPException(status_code=404, detail="card not found")
    audit_action(principal, "reviews.run", "ALLOW", card_id)
    return {"review": result}
