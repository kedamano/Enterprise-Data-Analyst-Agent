"""Report delivery — share links, annotations, templates, XLSX/PPTX export."""
from __future__ import annotations

import io
import json
import threading
import zipfile
from pathlib import Path
from typing import Any, Optional
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, new_id, now

_DEFAULT_PATH = Path("data") / "reports" / "delivery.json"


class ShareLink(BaseModel):
    token: str
    session_id: str
    created_by: str = ""
    expires_at: float
    revoked: bool = False
    created_at: float = Field(default_factory=now)


class Annotation(BaseModel):
    id: str
    session_id: str
    author: str = ""
    text: str
    anchor: str = ""
    created_at: float = Field(default_factory=now)


class ReportTemplate(BaseModel):
    id: str
    name: str
    description: str = ""
    sections: list[str] = Field(default_factory=list)
    builtin: bool = True


_BUILTIN_TEMPLATES = [
    ReportTemplate(
        id="executive_summary",
        name="管理层摘要",
        description="结论先行，适合周会/月会汇报",
        sections=["核心结论", "关键指标", "变化与原因", "行动建议", "风险与限制"],
    ),
    ReportTemplate(
        id="weekly_business",
        name="周度经营复盘",
        description="按指标/区域/渠道复盘本周变化",
        sections=["本周概览", "指标变化", "区域与渠道", "异常与洞察", "下周关注"],
    ),
    ReportTemplate(
        id="deep_dive",
        name="专题深度分析",
        description="问题定义 → 证据 → 归因 → 建议",
        sections=["问题定义", "数据与口径", "证据链", "归因分析", "结论与建议", "附录"],
    ),
]


class ReportDeliveryStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"shares": [], "annotations": []}
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                return {"shares": [], "annotations": []}
            data = json.loads(raw)
            return {"shares": list(data.get("shares") or []), "annotations": list(data.get("annotations") or [])}
        except Exception:
            return {"shares": [], "annotations": []}

    def _save(self, state: dict[str, Any]) -> None:
        atomic_write_json(self.path, {"version": 1, **state})

    def create_share(self, session_id: str, *, created_by: str = "", ttl_hours: int = 72) -> ShareLink:
        if not session_id:
            raise ValueError("session_id is required")
        link = ShareLink(
            token=new_id("sh"),
            session_id=session_id,
            created_by=created_by,
            expires_at=now() + max(1, int(ttl_hours)) * 3600,
        )
        with self._lock:
            state = self._load()
            state["shares"].append(link.model_dump())
            self._save(state)
        return link

    def get_share(self, token: str) -> Optional[ShareLink]:
        with self._lock:
            for raw in self._load()["shares"]:
                if raw.get("token") == token:
                    link = ShareLink.model_validate(raw)
                    if link.revoked or link.expires_at <= now():
                        return None
                    return link
            return None

    def revoke_share(self, token: str) -> bool:
        with self._lock:
            state = self._load()
            for raw in state["shares"]:
                if raw.get("token") == token:
                    raw["revoked"] = True
                    self._save(state)
                    return True
            return False

    def list_shares(self, session_id: str | None = None) -> list[ShareLink]:
        with self._lock:
            rows = [ShareLink.model_validate(x) for x in self._load()["shares"]]
        if session_id:
            rows = [r for r in rows if r.session_id == session_id]
        return rows

    def add_annotation(self, session_id: str, author: str, text: str, anchor: str = "") -> Annotation:
        if not session_id or not text.strip():
            raise ValueError("session_id and text are required")
        ann = Annotation(id=new_id("ann"), session_id=session_id, author=author or "", text=text.strip()[:2000], anchor=anchor or "")
        with self._lock:
            state = self._load()
            state["annotations"].append(ann.model_dump())
            self._save(state)
        return ann

    def list_annotations(self, session_id: str) -> list[Annotation]:
        with self._lock:
            rows = [Annotation.model_validate(x) for x in self._load()["annotations"] if x.get("session_id") == session_id]
        return rows

    def delete_annotation(self, annotation_id: str) -> bool:
        with self._lock:
            state = self._load()
            before = len(state["annotations"])
            state["annotations"] = [x for x in state["annotations"] if x.get("id") != annotation_id]
            if len(state["annotations"]) == before:
                return False
            self._save(state)
            return True

    def templates(self) -> list[ReportTemplate]:
        return list(_BUILTIN_TEMPLATES)

    def render_template(self, template_id: str, report: str) -> dict[str, Any]:
        template = next((t for t in _BUILTIN_TEMPLATES if t.id == template_id), None)
        if template is None:
            raise ValueError("template not found")
        return {
            "template": template.model_dump(),
            "report": report,
            "outline": [f"## {s}" for s in template.sections],
        }


def export_xlsx(report: str, tables: list[dict[str, Any]] | None = None) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "报告"
    for i, line in enumerate((report or "").splitlines(), start=1):
        ws.cell(row=i, column=1, value=line[:32000])
    for idx, table in enumerate(tables or [], start=1):
        sheet = wb.create_sheet(title=f"数据{idx}"[:31])
        rows = table.get("rows") if isinstance(table, dict) else table
        if not isinstance(rows, list) or not rows:
            continue
        headers = list(rows[0].keys()) if isinstance(rows[0], dict) else ["value"]
        sheet.append(headers)
        for row in rows[:5000]:
            if isinstance(row, dict):
                sheet.append([row.get(h) for h in headers])
            else:
                sheet.append([row])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _slide_xml(title: str, lines: list[str]) -> str:
    paras = [f'<a:p><a:r><a:rPr lang="zh-CN" sz="2800" b="1"/><a:t>{escape(title)}</a:t></a:r></a:p>']
    for line in lines[:12]:
        paras.append(f'<a:p><a:r><a:rPr lang="zh-CN" sz="1600"/><a:t>{escape(str(line)[:200])}</a:t></a:r></a:p>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Content"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="457200" y="457200"/><a:ext cx="8229600" cy="4572000"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        f'<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>{"".join(paras)}</p:txBody></p:sp>'
        '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
    )


def export_pptx(title: str, lines: list[str]) -> bytes:
    """Minimal single-slide PPTX (no python-pptx dependency)."""
    slide = _slide_xml(title, lines)
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '</Relationships>'
    )
    presentation = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
        '<p:sldSz cx="9144000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/>'
        '</p:presentation>'
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>'
        '</Relationships>'
    )
    slide_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '</Relationships>'
    )
    layout = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank">'
        '<p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
    )
    layout_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
        '</Relationships>'
    )
    master = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '</p:spTree></p:cSld>'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" '
        'accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
        '</p:sldMaster>'
    )
    master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        '</Relationships>'
    )
    theme = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Office">'
        '<a:themeElements><a:clrScheme name="Office">'
        '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
        '<a:dk2><a:srgbClr val="1F497D"/></a:dk2><a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
        '<a:accent1><a:srgbClr val="4F81BD"/></a:accent1><a:accent2><a:srgbClr val="C0504D"/></a:accent2>'
        '<a:accent3><a:srgbClr val="9BBB59"/></a:accent3><a:accent4><a:srgbClr val="8064A2"/></a:accent4>'
        '<a:accent5><a:srgbClr val="4BACC6"/></a:accent5><a:accent6><a:srgbClr val="F79646"/></a:accent6>'
        '<a:hlink><a:srgbClr val="0000FF"/></a:hlink><a:folHlink><a:srgbClr val="800080"/></a:folHlink>'
        '</a:clrScheme><a:fontScheme name="Office"><a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
        '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme>'
        '<a:fmtScheme name="Office"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>'
        '</a:themeElements></a:theme>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("ppt/presentation.xml", presentation)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slides/slide1.xml", slide)
        zf.writestr("ppt/slides/_rels/slide1.xml.rels", slide_rels)
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", layout)
        zf.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", layout_rels)
        zf.writestr("ppt/slideMasters/slideMaster1.xml", master)
        zf.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", master_rels)
        zf.writestr("ppt/theme/theme1.xml", theme)
    return buf.getvalue()


_service: Optional[ReportDeliveryStore] = None
_service_lock = threading.Lock()


def get_service() -> ReportDeliveryStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = ReportDeliveryStore()
    return _service


def set_service(service: Optional[ReportDeliveryStore]) -> None:
    global _service
    _service = service


__all__ = [
    "Annotation",
    "ReportDeliveryStore",
    "ReportTemplate",
    "ShareLink",
    "export_pptx",
    "export_xlsx",
    "get_service",
    "set_service",
]
