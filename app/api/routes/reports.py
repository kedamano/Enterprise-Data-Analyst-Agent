"""Report delivery API — share links, annotations, templates, XLSX/PPTX."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor, scope_tenant, tenant_of
from ...core.reports.delivery import export_csv, export_html, export_pptx, export_xlsx, get_service
from ...core.security.auth import Principal, current_principal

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


class VersionIn(BaseModel):
    session_id: str = Field(..., min_length=1)
    report: str = ""
    author: str = ""
    note: str = ""


class DiffIn(BaseModel):
    version_a: str = Field(..., min_length=1)
    version_b: str = Field(..., min_length=1)


class HtmlIn(BaseModel):
    report: str = ""
    title: str = "分析报告"
    annotations: list[str] = Field(default_factory=list)


class CsvIn(BaseModel):
    tables: list[dict[str, Any]] = Field(default_factory=list)


@router.post("/share", status_code=201)
def create_share(body: ShareIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.share")
    try:
        link = get_service().create_share(body.session_id, created_by=principal.user_id, ttl_hours=body.ttl_hours, tenant=tenant_of(principal))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "reports.share", "ALLOW", link.token)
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
def revoke_share(token: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.share.revoke")
    if not get_service().revoke_share(token):
        raise HTTPException(status_code=404, detail="share link not found")
    audit_action(principal, "reports.share.revoke", "ALLOW", token)
    return {"ok": True}


@router.post("/annotations", status_code=201)
def add_annotation(body: AnnotationIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.annotation.add")
    try:
        ann = get_service().add_annotation(body.session_id, body.author or principal.user_id, body.text, body.anchor, tenant=tenant_of(principal))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "reports.annotation.add", "ALLOW", ann.id)
    return {"annotation": ann.model_dump()}


@router.get("/annotations")
def list_annotations(session_id: str = Query(..., min_length=1), principal: Principal = Depends(current_principal)):
    return {"annotations": [a.model_dump() for a in get_service().list_annotations(session_id, tenant=scope_tenant(principal))]}


@router.delete("/annotations/{annotation_id}")
def delete_annotation(annotation_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.annotation.delete")
    if not get_service().delete_annotation(annotation_id):
        raise HTTPException(status_code=404, detail="annotation not found")
    audit_action(principal, "reports.annotation.delete", "ALLOW", annotation_id)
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
def export_xlsx_route(body: XlsxIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.export.xlsx")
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
def export_pptx_route(body: PptxIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.export.pptx")
    data = export_pptx(body.title, body.lines)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": 'attachment; filename="analysis-report.pptx"'},
    )


@router.post("/export/html")
def export_html_route(body: HtmlIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.export.html")
    return Response(export_html(body.report, body.title, body.annotations), media_type="text/html; charset=utf-8")


@router.post("/export/csv")
def export_csv_route(body: CsvIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.export.csv")
    return Response(
        export_csv(body.tables),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="analysis-data.csv"'},
    )


@router.post("/versions", status_code=201)
def save_version(body: VersionIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "reports.version.save")
    row = get_service().save_version(body.session_id, body.report, author=body.author or principal.user_id, note=body.note, tenant=tenant_of(principal))
    audit_action(principal, "reports.version.save", "ALLOW", row.id)
    return {"version": row.model_dump()}


@router.get("/versions")
def list_versions(session_id: str = Query(..., min_length=1), principal: Principal = Depends(current_principal)):
    rows = get_service().list_versions(session_id, tenant=scope_tenant(principal))
    return {"versions": [r.model_dump() for r in rows]}


@router.post("/versions/diff")
def diff_versions(body: DiffIn, principal: Principal = Depends(current_principal)):
    try:
        return get_service().diff_versions(body.version_a, body.version_b)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
