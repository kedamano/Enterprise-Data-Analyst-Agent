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

_DEFAULT_PATH = Path("data") / "semantic_governance" / "metrics.json"


class MetricRecord(SemanticMetric):
    status: str = "draft"  # draft | pending | approved | rejected
    lineage: list[dict[str, str]] = Field(default_factory=list)
    review_note: str = ""
    created_at: float = Field(default_factory=now)


class SemanticGovernanceStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()

    def _load(self) -> list[MetricRecord]:
        if not self.path.exists():
            return []
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                return []
            data = json.loads(raw)
            if isinstance(data, dict):
                data = data.get("metrics", [])
            return [MetricRecord.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, rows: list[MetricRecord]) -> None:
        atomic_write_json(self.path, {"version": 1, "metrics": [r.model_dump() for r in rows]})

    def list_metrics(self, status: str | None = None) -> list[MetricRecord]:
        with self._lock:
            rows = self._load()
        if status:
            rows = [r for r in rows if r.status == status]
        return rows

    def get(self, metric: str) -> Optional[MetricRecord]:
        for r in self.list_metrics():
            if r.metric == metric:
                return r
        return None

    def upsert(self, data: dict[str, Any], *, actor: str = "") -> MetricRecord:
        record = MetricRecord.model_validate(data)
        if not record.metric or not record.sql_template:
            raise ValueError("metric and sql_template are required")
        if actor and not record.owner:
            record.owner = actor
        record.updated_at = now_iso()
        with self._lock:
            rows = self._load()
            existing = next((r for r in rows if r.metric == record.metric), None)
            if existing is not None:
                record.created_at = existing.created_at
                record.status = existing.status if record.status == "draft" else record.status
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

    def detect_conflicts(self) -> list[dict[str, Any]]:
        rows = self.list_metrics()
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

    def export_pack(self) -> dict[str, Any]:
        return {"version": 1, "exported_at": now(), "metrics": [r.model_dump() for r in self.list_metrics()]}

    def import_pack(self, pack: dict[str, Any], *, actor: str = "") -> dict[str, Any]:
        items = pack.get("metrics") if isinstance(pack, dict) else pack
        if not isinstance(items, list):
            raise ValueError("pack.metrics must be a list")
        imported = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            self.upsert(item, actor=actor)
            imported += 1
        return {"imported": imported}

    def stats(self) -> dict[str, Any]:
        rows = self.list_metrics()
        by_status: dict[str, int] = {}
        for r in rows:
            by_status[r.status] = by_status.get(r.status, 0) + 1
        return {
            "total": len(rows),
            "by_status": by_status,
            "conflicts": len(self.detect_conflicts()),
            "owners": len({r.owner for r in rows if r.owner}),
        }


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
