"""SEMANTIC/03 语义注册表 CRUD + 解析端点。

与 ``caliber.py`` 同构：注册表是显式管理动作，写故障对调用方抛。
解析端点走确定性 ``resolve_metrics``，供前端/评测检查语义层是否命中。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.agents.data_analyst import semantic_registry as _semantic_registry
from ...core.agents.data_analyst.semantic_registry import (
    SemanticMetric,
    TemplateParameter,
)
from ...core.agents.data_analyst.semantic_resolver import resolve_metrics

router = APIRouter(prefix="/chat", tags=["semantic"])


class TemplateParameterBody(BaseModel):
    name: str = Field(..., min_length=1)
    type: str = "string"
    required: bool = True
    default: str | None = None
    allow_from: str = ""


class SemanticMetricBody(BaseModel):
    metric: str = Field(..., min_length=1)
    display_name: str = Field(..., min_length=1)
    description: str = ""
    sql_template: str = Field(..., min_length=1)
    parameters: list[TemplateParameterBody] = Field(default_factory=list)
    allowed_dimensions: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)
    join_keys: list[dict[str, str]] = Field(default_factory=list)
    grain: str = ""
    unit: str = ""
    period_type: str = ""
    owner: str = ""
    version: str = "1.0"
    updated_at: str = ""


class SemanticCorrectionBody(BaseModel):
    metric: str = Field(..., min_length=1)
    correction: str = Field(..., min_length=1)
    question: str = ""
    session_id: str = ""
    tenant: str = ""


def _registry():
    return _semantic_registry._default_registry()


@router.get("/analyze/semantic")
def list_semantic_metrics(metric: str | None = Query(default=None)):
    """列出全部语义指标；带 ``metric`` 则取单条（无则 404）。"""
    if metric:
        spec = _registry().get(metric)
        if spec is None:
            raise HTTPException(status_code=404, detail=f"未登记语义指标: {metric}")
        return spec.model_dump()
    return [s.model_dump() for s in _registry().list_all()]


@router.post("/analyze/semantic", status_code=201)
def register_semantic_metric(body: SemanticMetricBody):
    """登记/覆盖一条语义指标（按 metric 主键幂等）。"""
    data = body.model_dump()
    data["parameters"] = [TemplateParameter(**p.model_dump()) for p in body.parameters]
    spec = SemanticMetric(**data)
    _registry().register(spec)
    return {"metric": body.metric, "ok": True}


@router.delete("/analyze/semantic")
def remove_semantic_metric(metric: str = Query(...)):
    """删除一条语义指标（不存在也 200）。"""
    _registry().remove(metric)
    return {"metric": metric, "ok": True}


@router.get("/analyze/semantic/resolve")
def resolve_semantic(query: str = Query(..., min_length=1)):
    """确定性语义解析，不调用 LLM；前端可用它做输入提示/澄清。"""
    result = resolve_metrics(query, _registry())
    return {
        "matched": [
            {
                "metric": m.metric.model_dump(),
                "score": m.score,
                "matched_terms": m.matched_terms,
            }
            for m in result.matched
        ],
        "unmatched_terms": result.unmatched_terms,
        "needs_clarification": result.needs_clarification,
        "clarification_questions": result.clarification_questions,
        "resolved_caliber": result.resolved_caliber,
    }


@router.post("/analyze/semantic/correct", status_code=201)
def correct_semantic(body: SemanticCorrectionBody):
    """记录用户对口径/指标映射的纠正，沉淀到澄清记忆，下次解析优先采用。

    这是「口径可纠正」的写入口：不改 SQL 模板本身（模板变更仍需管理员审核），
    只把用户的业务口径纠正记入 caliber registry，供 resolver 在后续问题中复用。
    """
    from ...core.agents.data_analyst.clarify_memory import (
        lookup_clarification,
        remember_clarification,
    )

    ok = remember_clarification(
        metric=body.metric,
        question=body.question or body.session_id,
        answer=body.correction,
        resolved_caliber=body.correction,
        tenant=body.tenant,
    )
    if not ok:
        raise HTTPException(status_code=500, detail="口径纠正保存失败")
    stored = lookup_clarification(body.metric) or {}
    return {
        "ok": True,
        "metric": body.metric,
        "correction": body.correction,
        "stored": stored,
    }


@router.get("/analyze/semantic/corrections")
def list_semantic_corrections(metric: str = Query(..., min_length=1)):
    """读取某指标最近一次用户口径纠正（无则返回 null）。"""
    from ...core.agents.data_analyst.clarify_memory import lookup_clarification

    return {"metric": metric, "correction": lookup_clarification(metric)}
