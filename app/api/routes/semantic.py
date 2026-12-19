"""SEMANTIC/03 语义注册表 CRUD + 解析端点。

与 ``caliber.py`` 同构：注册表是显式管理动作，写故障对调用方抛。
解析端点走确定性 ``resolve_metrics``，供前端/评测检查语义层是否命中。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.agents.data_analyst.semantic_registry import (
    SemanticMetric,
    TemplateParameter,
    _default_registry,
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


def _registry():
    return _default_registry()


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
