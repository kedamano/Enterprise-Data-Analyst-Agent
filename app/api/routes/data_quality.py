"""Data quality profiling API."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.data_quality.profiler import check_schema_drift, profile_csv, profile_rows, profile_sqlite

router = APIRouter(prefix="/data-quality", tags=["data-quality"])


class ProfileIn(BaseModel):
    path: str = ""
    table: str | None = None
    rows: list[dict[str, Any]] | None = None


class DriftIn(BaseModel):
    expected: dict[str, list[str]] = Field(default_factory=dict)
    actual: dict[str, list[str]] = Field(default_factory=dict)


@router.get("/dialects")
def dialects():
    return {"dialects": ["sqlite", "duckdb", "excel", "mysql", "postgresql", "clickhouse"]}


@router.post("/profile")
def profile(body: ProfileIn):
    try:
        if body.rows is not None:
            return profile_rows(body.rows, table=body.table or "")
        if not body.path:
            raise ValueError("path or rows is required")
        p = Path(body.path)
        if p.suffix.lower() == ".csv":
            return profile_csv(p)
        return profile_sqlite(p, table=body.table)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/schema-drift")
def schema_drift(body: DriftIn):
    return check_schema_drift(body.expected, body.actual)
