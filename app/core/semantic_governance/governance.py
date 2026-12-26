"""Semantic governance — metric catalog with approval, lineage and conflicts."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Optional

from pydantic import Field

from ..agents.data_analyst.semantic_registry import (
    SemanticMetric,
    TemplateParameter,
    _default_registry,
)
from ..alma.common import atomic_write_json, now
from ..alma.sqlite_store import SqliteJsonStore

_DEFAULT_PATH = Path("data") / "alma.db"


class MetricRecord(SemanticMetric):
    status: str = "draft"  # draft | pending | approved | rejected
    lineage: list[dict[str, str]] = Field(default_factory=list)
    review_note: str = ""
    tenant: str = ""
    history: list[dict[str, Any]] = Field(default_factory=list)
    created_at: float = Field(default_factory=now)


class SemanticGovernanceStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="semantic_governance")

    def _load(self) -> list[MetricRecord]:
        try:
            data = self._db.load({"version": 1, "metrics": []})
            if isinstance(data, dict):
                data = data.get("metrics", [])
            return [MetricRecord.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, rows: list[MetricRecord]) -> None:
        self._db.save({"version": 1, "metrics": [r.model_dump() for r in rows]})

    def list_metrics(self, status: str | None = None, tenant: str | None = None) -> list[MetricRecord]:
        with self._lock:
            rows = self._load()
        if status:
            rows = [r for r in rows if r.status == status]
        if tenant:
            rows = [r for r in rows if (r.tenant or "default") == tenant]
        return rows

    def get(self, metric: str, tenant: str | None = None) -> Optional[MetricRecord]:
        for r in self.list_metrics(tenant=tenant):
            if r.metric == metric:
                return r
        return None

    def upsert(self, data: dict[str, Any], *, actor: str = "", tenant: str = "") -> MetricRecord:
        record = MetricRecord.model_validate(data)
        if not record.metric or not record.sql_template:
            raise ValueError("metric and sql_template are required")
        if actor and not record.owner:
            record.owner = actor
        if tenant and not record.tenant:
            record.tenant = tenant
        record.updated_at = now_iso()
        with self._lock:
            rows = self._load()
            existing = next((r for r in rows if r.metric == record.metric), None)
            if existing is not None:
                record.created_at = existing.created_at
                record.status = existing.status if record.status == "draft" else record.status
                record.history = list(existing.history)
                if record.version == existing.version:
                    record.version = _bump_version(existing.version)
                record.history.append({
                    "version": existing.version,
                    "at": now_iso(),
                    "actor": actor or existing.owner,
                    "snapshot": existing.model_dump(exclude={"history"}),
                })
                record.history = record.history[-50:]
            rows = [r for r in rows if r.metric != record.metric]
            rows.append(record)
            self._save(rows)
        return record

    def submit(self, metric: str) -> Optional[MetricRecord]:
        return self._set_status(metric, "pending")

    def approve(self, metric: str, reviewer: str = "", note: str = "") -> Optional[MetricRecord]:
        record = self._set_status(metric, "approved", reviewer=reviewer, note=note)
        if record is not None:
            spec = SemanticMetric(**{k: v for k, v in record.model_dump().items() if k in SemanticMetric.model_fields})
            _default_registry().register(spec)
        return record

    def reject(self, metric: str, reviewer: str = "", note: str = "") -> Optional[MetricRecord]:
        return self._set_status(metric, "rejected", reviewer=reviewer, note=note)

    def _set_status(self, metric: str, status: str, *, reviewer: str = "", note: str = "") -> Optional[MetricRecord]:
        with self._lock:
            rows = self._load()
            for i, r in enumerate(rows):
                if r.metric != metric:
                    continue
                r.status = status
                r.review_note = note or (f"reviewed by {reviewer}" if reviewer else "")
                r.updated_at = now_iso()
                rows[i] = r
                self._save(rows)
                return r
            return None

    def delete(self, metric: str) -> bool:
        with self._lock:
            rows = self._load()
            kept = [r for r in rows if r.metric != metric]
            if len(kept) == len(rows):
                return False
            self._save(kept)
        try:
            _default_registry().remove(metric)
        except Exception:
            pass
        return True

    def detect_conflicts(self, tenant: str | None = None) -> list[dict[str, Any]]:
        rows = self.list_metrics(tenant=tenant)
        conflicts: list[dict[str, Any]] = []
        for i, a in enumerate(rows):
            for b in rows[i + 1:]:
                reasons: list[str] = []
                if a.display_name.strip() and a.display_name.strip() == b.display_name.strip():
                    reasons.append("same display_name")
                overlap = set(a.synonyms) & set(b.synonyms)
                if overlap:
                    reasons.append(f"overlapping synonyms: {', '.join(sorted(overlap))}")
                if reasons:
                    conflicts.append({"metric_a": a.metric, "metric_b": b.metric, "reasons": reasons})
        return conflicts

    def lineage(self, metric: str) -> dict[str, Any]:
        record = self.get(metric)
        if record is None:
            return {"metric": metric, "nodes": [], "edges": []}
        nodes = [{"id": record.metric, "label": record.display_name, "owner": record.owner, "version": record.version}]
        edges = list(record.lineage)
        for edge in record.lineage:
            for key in ("from", "to"):
                node_id = edge.get(key)
                if node_id and all(n["id"] != node_id for n in nodes):
                    nodes.append({"id": node_id, "label": node_id})
        return {"metric": metric, "nodes": nodes, "edges": edges}

    def validate(self, metric: str) -> dict[str, Any]:
        record = self.get(metric)
        if record is None:
            return {"ok": False, "error": "metric not found", "violations": []}
        sql = record.sql_template
        import re

        sql = re.sub(r"\{\{[^}]+\}\}", "1", sql)
        try:
            from ..agents.data_analyst.sql_ast_guard import check_sql

            ok, violations, detail = check_sql(sql, {}, engine="sqlite")
        except Exception as exc:
            return {"ok": False, "error": f"validator unavailable: {exc}", "violations": []}
        return {"ok": bool(ok), "violations": violations, "detail": detail}

    def history(self, metric: str) -> list[dict[str, Any]]:
        record = self.get(metric)
        return list(record.history) if record else []

    def rollback(self, metric: str, version: str, *, actor: str = "") -> Optional[MetricRecord]:
        record = self.get(metric)
        if record is None:
            return None
        snapshot = next((h.get("snapshot") for h in record.history if str(h.get("version")) == str(version)), None)
        if not snapshot:
            return None
        current = record.model_dump(exclude={"history"})
        restored = MetricRecord.model_validate({**snapshot, "history": record.history + [{
            "version": record.version,
            "at": now_iso(),
            "actor": actor or record.owner,
            "snapshot": current,
        }]})
        restored.version = version
        restored.updated_at = now_iso()
        with self._lock:
            rows = self._load()
            rows = [r for r in rows if r.metric != metric]
            rows.append(restored)
            self._save(rows)
        return restored

    def impact(self, metric: str) -> dict[str, Any]:
        rows = self.list_metrics()
        upstream: list[str] = []
        downstream: list[str] = []
        for r in rows:
            for edge in r.lineage:
                if edge.get("from") == metric and r.metric != metric:
                    downstream.append(r.metric)
                if edge.get("to") == metric and r.metric != metric:
                    upstream.append(r.metric)
        return {"metric": metric, "upstream": sorted(set(upstream)), "downstream": sorted(set(downstream))}

    def export_pack(self, tenant: str | None = None) -> dict[str, Any]:
        return {"version": 1, "exported_at": now(), "metrics": [r.model_dump() for r in self.list_metrics(tenant=tenant)]}

    def import_pack(self, pack: dict[str, Any], *, actor: str = "", tenant: str = "") -> dict[str, Any]:
        items = pack.get("metrics") if isinstance(pack, dict) else pack
        if not isinstance(items, list):
            raise ValueError("pack.metrics must be a list")
        imported = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            self.upsert(item, actor=actor, tenant=tenant)
            imported += 1
        return {"imported": imported}

    def stats(self, tenant: str | None = None) -> dict[str, Any]:
        rows = self.list_metrics(tenant=tenant)
        by_status: dict[str, int] = {}
        for r in rows:
            by_status[r.status] = by_status.get(r.status, 0) + 1
        return {
            "total": len(rows),
            "by_status": by_status,
            "conflicts": len(self.detect_conflicts(tenant=tenant)),
            "owners": len({r.owner for r in rows if r.owner}),
        }


def _bump_version(version: str) -> str:
    parts = str(version or "1.0").split(".")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return "1.1"
    if len(nums) == 1:
        nums.append(1)
    else:
        nums[-1] += 1
    return ".".join(str(n) for n in nums)


def now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


_service: Optional[SemanticGovernanceStore] = None
_service_lock = threading.Lock()


def get_service() -> SemanticGovernanceStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = SemanticGovernanceStore()
    return _service


def set_service(service: Optional[SemanticGovernanceStore]) -> None:
    global _service
    _service = service


__all__ = [
    "MetricRecord",
    "SemanticGovernanceStore",
    "get_service",
    "set_service",
]
