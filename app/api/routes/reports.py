"""Report delivery API — share links, annotations, templates, XLSX/PPTX."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...core.reports.delivery import export_pptx, export_xlsx, get_service

router = APIRouter(prefix="/reports", tags=["reports"])


class ShareIn(BaseModel):
    session_id: str = Field(..., min_length=1)
    ttl_hours: int = 72


class AnnotationIn(BaseModel):
    session_id: str = Field(..., min_length=1)
    author: str = ""
    text: str = Field(..., min_length=1)
    anchor: str = ""


class RenderIn(BaseModel):
    report: str = ""


class XlsxIn(BaseModel):
    report: str = ""
    tables: list[dict[str, Any]] = Field(default_factory=list)


class PptxIn(BaseModel):
    title: str = "分析报告"
    lines: list[str] = Field(default_factory=list)


@router.post("/share", status_code=201)
def create_share(body: ShareIn):
    try:
        link = get_service().create_share(body.session_id, ttl_hours=body.ttl_hours)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"share": link.model_dump()}


@router.get("/share/{token}")
def get_share(token: str):
    link = get_service().get_share(token)
    if link is None:
        raise HTTPException(status_code=404, detail="share link not found or expired")
    report = ""
    try:
        from ...core.agents.data_analyst.checkpoint import load as checkpoint_load

        state = checkpoint_load(link.session_id)
        report = getattr(state, "report", "") if state else ""
    except Exception:
        report = ""
    return {"share": link.model_dump(), "report": report}


@router.delete("/share/{token}")
def revoke_share(token: str):
    if not get_service().revoke_share(token):
        raise HTTPException(status_code=404, detail="share link not found")
    return {"ok": True}


@router.post("/annotations", status_code=201)
def add_annotation(body: AnnotationIn):
    try:
        ann = get_service().add_annotation(body.session_id, body.author, body.text, body.anchor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"annotation": ann.model_dump()}


@router.get("/annotations")
def list_annotations(session_id: str = Query(..., min_length=1)):
    return {"annotations": [a.model_dump() for a in get_service().list_annotations(session_id)]}


@router.delete("/annotations/{annotation_id}")
def delete_annotation(annotation_id: str):
    if not get_service().delete_annotation(annotation_id):
        raise HTTPException(status_code=404, detail="annotation not found")
    return {"ok": True}


@router.get("/templates")
def templates():
    return {"templates": [t.model_dump() for t in get_service().templates()]}


@router.post("/templates/{template_id}/render")
def render_template(template_id: str, body: RenderIn):
    try:
        return get_service().render_template(template_id, body.report)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/export/xlsx")
def export_xlsx_route(body: XlsxIn):
    try:
        data = export_xlsx(body.report, body.tables)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"xlsx export failed: {exc}") from exc
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="analysis-report.xlsx"'},
    )


@router.post("/export/pptx")
def export_pptx_route(body: PptxIn):
    data = export_pptx(body.title, body.lines)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": 'attachment; filename="analysis-report.pptx"'},
    )
