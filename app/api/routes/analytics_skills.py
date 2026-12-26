"""Diagnostic / forecast skills API."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.skills.analytics_skills import SKILLS, run_skill

router = APIRouter(prefix="/analytics-skills", tags=["analytics-skills"])


class SkillRun(BaseModel):
    skill: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)


@router.get("")
def list_skills():
    return {"skills": sorted(SKILLS.keys())}


@router.post("/run")
def run(body: SkillRun):
    try:
        return run_skill(body.skill, body.payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
