"""Proactive insights — alert rules, anomaly digest and weekly change report."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, new_id, now
from ..alma.sqlite_store import SqliteJsonStore

_DEFAULT_PATH = Path("data") / "alma.db"


class AlertRule(BaseModel):
    id: str = ""
    name: str
    metric: str
    condition: str = "change_pct_gt"  # gt | lt | change_pct_gt | change_pct_lt
    threshold: float = 10.0
    enabled: bool = True
    tenant: str = ""
    created_at: float = Field(default_factory=now)


class Insight(BaseModel):
    id: str
    rule_id: str
    title: str
    detail: str
    severity: str = "warning"  # info | warning | critical
    metric: str
    value: float = 0.0
    previous: float = 0.0
    change_pct: float = 0.0
    status: str = "open"
    tenant: str = ""
    created_at: float = Field(default_factory=now)


class InsightStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="insights")

    def _load(self) -> dict[str, Any]:
        try:
            data = self._db.load({"rules": [], "insights": []})
            return {"rules": list(data.get("rules") or []), "insights": list(data.get("insights") or [])}
        except Exception:
            return {"rules": [], "insights": []}

    def _save(self, state: dict[str, Any]) -> None:
        self._db.save({"version": 1, **state})

    def list_rules(self, tenant: str | None = None) -> list[AlertRule]:
        with self._lock:
            rows = [AlertRule.model_validate(r) for r in self._load()["rules"]]
        if tenant:
            rows = [r for r in rows if (r.tenant or "default") == tenant]
        return rows

    def add_rule(self, data: dict[str, Any], *, tenant: str = "") -> AlertRule:
        rule = AlertRule.model_validate(data)
        if tenant and not rule.tenant:
            rule.tenant = tenant
        if not rule.id:
            rule.id = new_id("rule")
        if rule.condition not in ("gt", "lt", "change_pct_gt", "change_pct_lt"):
            raise ValueError("condition must be gt, lt, change_pct_gt or change_pct_lt")
        with self._lock:
            state = self._load()
            state["rules"] = [r for r in state["rules"] if r.get("id") != rule.id] + [rule.model_dump()]
            self._save(state)
        return rule

    def delete_rule(self, rule_id: str, tenant: str | None = None) -> bool:
        with self._lock:
            state = self._load()
            before = len(state["rules"])
            state["rules"] = [
                r for r in state["rules"]
                if r.get("id") != rule_id or (tenant and (r.get("tenant") or "default") != tenant)
            ]
            if len(state["rules"]) == before:
                return False
            self._save(state)
            return True

    def list_insights(self, status: str | None = None, tenant: str | None = None) -> list[Insight]:
        with self._lock:
            rows = [Insight.model_validate(x) for x in self._load()["insights"]]
        if status:
            rows = [r for r in rows if r.status == status]
        if tenant:
            rows = [r for r in rows if (r.tenant or "default") == tenant]
        return rows

    def acknowledge(self, insight_id: str, tenant: str | None = None) -> Optional[Insight]:
        with self._lock:
            state = self._load()
            for i, raw in enumerate(state["insights"]):
                if raw.get("id") != insight_id:
                    continue
                if tenant and (raw.get("tenant") or "default") != tenant:
                    continue
                raw["status"] = "acknowledged"
                state["insights"][i] = raw
                self._save(state)
                return Insight.model_validate(raw)
            return None

    def scan(self, series: dict[str, list[float]], *, tenant: str = "") -> list[Insight]:
        rules = self.list_rules(tenant=tenant or None)
        created: list[Insight] = []
        for rule in rules:
            if not rule.enabled:
                continue
            values = [float(v) for v in (series.get(rule.metric) or [])]
            if not values:
                continue
            current = values[-1]
            previous = values[-2] if len(values) > 1 else current
            change_pct = ((current - previous) / abs(previous) * 100.0) if previous else 0.0
            triggered = False
            if rule.condition == "gt":
                triggered = current > rule.threshold
            elif rule.condition == "lt":
                triggered = current < rule.threshold
            elif rule.condition == "change_pct_gt":
                triggered = change_pct > rule.threshold
            elif rule.condition == "change_pct_lt":
                triggered = change_pct < -abs(rule.threshold)
            if not triggered:
                continue
            severity = "critical" if abs(change_pct) >= max(20.0, abs(rule.threshold) * 2) else "warning"
            insight = Insight(
                id=new_id("ins"),
                rule_id=rule.id,
                title=f"{rule.name}：{rule.metric} 触发",
                detail=f"{rule.metric} 当前 {current:.4g}，上期 {previous:.4g}，变化 {change_pct:.2f}%（阈值 {rule.threshold}）",
                severity=severity,
                metric=rule.metric,
                value=current,
                previous=previous,
                change_pct=round(change_pct, 2),
                tenant=rule.tenant or tenant or "",
            )
            created.append(insight)
        if created:
            with self._lock:
                state = self._load()
                state["insights"] = (state["insights"] + [i.model_dump() for i in created])[-500:]
                self._save(state)
        return created

    def digest(self, tenant: str | None = None) -> dict[str, Any]:
        rows = self.list_insights(status="open", tenant=tenant)
        by_severity: dict[str, int] = {}
        for r in rows:
            by_severity[r.severity] = by_severity.get(r.severity, 0) + 1
        lines = [f"主动洞察：{len(rows)} 条待处理"]
        for r in rows[:10]:
            lines.append(f"- [{r.severity}] {r.title}：{r.detail}")
        return {"open": len(rows), "by_severity": by_severity, "text": "\n".join(lines), "insights": [r.model_dump() for r in rows[:20]]}

    def weekly_change_report(self, series: dict[str, list[float]]) -> dict[str, Any]:
        rows = []
        for metric, values in series.items():
            nums = [float(v) for v in values]
            if not nums:
                continue
            current = nums[-1]
            previous = nums[-2] if len(nums) > 1 else current
            change_pct = ((current - previous) / abs(previous) * 100.0) if previous else 0.0
            rows.append({
                "metric": metric,
                "current": current,
                "previous": previous,
                "change_pct": round(change_pct, 2),
                "direction": "up" if change_pct > 0 else ("down" if change_pct < 0 else "flat"),
            })
        rows.sort(key=lambda r: abs(r["change_pct"]), reverse=True)
        lines = ["本周变化报告"] + [
            f"- {r['metric']}：{r['previous']:.4g} → {r['current']:.4g}（{r['change_pct']:+.2f}%）" for r in rows
        ]
        return {"rows": rows, "text": "\n".join(lines)}


_service: Optional[InsightStore] = None
_service_lock = threading.Lock()


def get_service() -> InsightStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = InsightStore()
    return _service


def set_service(service: Optional[InsightStore]) -> None:
    global _service
    _service = service


__all__ = ["AlertRule", "Insight", "InsightStore", "get_service", "set_service"]
