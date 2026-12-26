"""Proactive insights API."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor, scope_tenant, tenant_of
from ...core.insights.engine import get_service
from ...core.insights.notifications import get_service as get_notification_service
from ...core.insights.scheduler import get_scheduler
from ...core.security.auth import Principal, current_principal

router = APIRouter(prefix="/insights", tags=["insights"])


class RuleIn(BaseModel):
    id: str = ""
    name: str = Field(..., min_length=1)
    metric: str = Field(..., min_length=1)
    condition: str = "change_pct_gt"
    threshold: float = 10.0
    enabled: bool = True


class SeriesIn(BaseModel):
    series: dict[str, list[float]] = Field(default_factory=dict)


class SchedulerStart(BaseModel):
    interval_s: float = 300.0
    channels: list[str] = Field(default_factory=lambda: ["in_app"])
    webhook_url: str = ""
    email_to: str = ""


@router.get("/rules")
def list_rules(principal: Principal = Depends(current_principal)):
    return {"rules": [r.model_dump() for r in get_service().list_rules(tenant=scope_tenant(principal))]}


@router.post("/rules", status_code=201)
def add_rule(body: RuleIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.rule.add")
    try:
        rule = get_service().add_rule(body.model_dump(), tenant=tenant_of(principal))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "insights.rule.add", "ALLOW", rule.id)
    return {"rule": rule.model_dump()}


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.rule.delete")
    if not get_service().delete_rule(rule_id, tenant=scope_tenant(principal)):
        raise HTTPException(status_code=404, detail="rule not found")
    audit_action(principal, "insights.rule.delete", "ALLOW", rule_id)
    return {"ok": True}


@router.post("/scan")
def scan(body: SeriesIn, principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.scan")
    result = get_service().scan(body.series, tenant=tenant_of(principal))
    audit_action(principal, "insights.scan", "ALLOW", str(len(result)))
    return {"insights": [i.model_dump() for i in result]}


@router.get("/list")
def list_insights(status: str | None = None, principal: Principal = Depends(current_principal)):
    return {"insights": [i.model_dump() for i in get_service().list_insights(status=status, tenant=scope_tenant(principal))]}


@router.post("/{insight_id}/ack")
def acknowledge(insight_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.ack")
    insight = get_service().acknowledge(insight_id, tenant=scope_tenant(principal))
    if insight is None:
        raise HTTPException(status_code=404, detail="insight not found")
    audit_action(principal, "insights.ack", "ALLOW", insight_id)
    return {"insight": insight.model_dump()}


@router.get("/digest")
def digest(principal: Principal = Depends(current_principal)):
    return get_service().digest(tenant=scope_tenant(principal))


@router.post("/weekly-report")
def weekly_report(body: SeriesIn, principal: Principal = Depends(current_principal)):
    return get_service().weekly_change_report(body.series)


@router.get("/scheduler/status")
def scheduler_status(principal: Principal = Depends(current_principal)):
    return get_scheduler().status()


@router.post("/scheduler/start")
def scheduler_start(body: SchedulerStart | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.scheduler.start")
    body = body or SchedulerStart()
    sched = get_scheduler()
    sched.channels = list(body.channels or ["in_app"])
    sched.webhook_url = body.webhook_url or ""
    sched.email_to = body.email_to or ""
    sched.tenant = tenant_of(principal)
    result = sched.start(interval_s=body.interval_s)
    audit_action(principal, "insights.scheduler.start", "ALLOW", str(body.interval_s))
    return result


@router.post("/scheduler/stop")
def scheduler_stop(principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.scheduler.stop")
    result = get_scheduler().stop()
    audit_action(principal, "insights.scheduler.stop", "ALLOW")
    return result


@router.post("/scheduler/run")
def scheduler_run(body: SeriesIn | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.scheduler.run")
    sched = get_scheduler()
    sched.tenant = tenant_of(principal)
    result = sched.run_once(body.series if body and body.series else None)
    audit_action(principal, "insights.scheduler.run", "ALLOW", str(result.get("created", 0)))
    return result


@router.get("/notifications")
def list_notifications(unread_only: bool = False, limit: int = 100, principal: Principal = Depends(current_principal)):
    rows = get_notification_service().list(tenant=scope_tenant(principal), unread_only=unread_only, limit=limit)
    return {"notifications": [r.model_dump() for r in rows]}


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "insights.notification.read")
    row = get_notification_service().mark_read(notification_id, tenant=scope_tenant(principal))
    if row is None:
        raise HTTPException(status_code=404, detail="notification not found")
    return {"notification": row.model_dump()}
