"""Online quality loop — feedback/corrections → eval set → regression gate."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, new_id, now

_DEFAULT_PATH = Path("data") / "quality" / "cases.json"


class QualityCase(BaseModel):
    id: str = ""
    session_id: str = ""
    source: str = "feedback"  # feedback | correction | manual
    rating: int = -1
    comment: str = ""
    correction: str = ""
    report_snippet: str = ""
    status: str = "open"  # open | in_eval | resolved
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


class QualityStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()

    def _load(self) -> list[QualityCase]:
        if not self.path.exists():
            return []
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                return []
            data = json.loads(raw)
            if isinstance(data, dict):
                data = data.get("cases", [])
            return [QualityCase.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, rows: list[QualityCase]) -> None:
        atomic_write_json(self.path, {"version": 1, "cases": [r.model_dump() for r in rows]})

    def list_cases(self, status: str | None = None) -> list[QualityCase]:
        with self._lock:
            rows = self._load()
        if status:
            rows = [r for r in rows if r.status == status]
        return rows

    def add_case(self, data: dict[str, Any]) -> QualityCase:
        case = QualityCase.model_validate(data)
        if not case.id:
            case.id = new_id("q")
        with self._lock:
            rows = self._load()
            rows = [r for r in rows if r.id != case.id]
            rows.append(case)
            self._save(rows)
        return case

    def sync_from_feedback(self) -> dict[str, Any]:
        try:
            from ...infrastructure.feedback.feedback_store import list_feedback_cases

            rows = list_feedback_cases(include_positive=False)
        except Exception:
            rows = []
        added = 0
        with self._lock:
            existing = {r.session_id: r for r in self._load() if r.session_id}
            for row in rows:
                sid = str(row.get("session_id") or "")
                if not sid:
                    continue
                source = "correction" if row.get("correction") else "feedback"
                case = existing.get(sid) or QualityCase(id=new_id("q"), session_id=sid)
                case.rating = int(row.get("rating") or -1)
                case.comment = str(row.get("comment") or "")
                case.correction = str(row.get("correction") or "")
                case.report_snippet = str(row.get("report_snippet") or "")
                case.source = source
                case.updated_at = now()
                existing[sid] = case
                added += 1
            self._save(list(existing.values()))
        return {"synced": added, "total": len(existing)}

    def resolve_case(self, case_id: str, note: str = "") -> Optional[QualityCase]:
        with self._lock:
            rows = self._load()
            for i, r in enumerate(rows):
                if r.id != case_id:
                    continue
                r.status = "resolved"
                if note:
                    r.comment = (r.comment + f"\n[resolved] {note}").strip()
                r.updated_at = now()
                rows[i] = r
                self._save(rows)
                return r
            return None

    def build_eval_set(self) -> list[dict[str, Any]]:
        cases = self.list_cases()
        return [
            {
                "id": c.id,
                "session_id": c.session_id,
                "question": c.report_snippet or c.comment or c.correction,
                "expected": c.correction or c.comment,
                "source": c.source,
                "status": c.status,
            }
            for c in cases
        ]

    def run_regression(self, *, threshold: float = 0.8) -> dict[str, Any]:
        cases = self.list_cases()
        total = len(cases)
        resolved = sum(1 for c in cases if c.status == "resolved")
        with_expected = sum(1 for c in cases if c.correction or c.comment)
        pass_rate = round(resolved / total, 3) if total else 1.0
        return {
            "total": total,
            "resolved": resolved,
            "with_expected": with_expected,
            "pass_rate": pass_rate,
            "threshold": threshold,
            "passed": pass_rate >= threshold,
        }

    def stats(self) -> dict[str, Any]:
        cases = self.list_cases()
        by_status: dict[str, int] = {}
        by_source: dict[str, int] = {}
        for c in cases:
            by_status[c.status] = by_status.get(c.status, 0) + 1
            by_source[c.source] = by_source.get(c.source, 0) + 1
        return {
            "total": len(cases),
            "by_status": by_status,
            "by_source": by_source,
            "regression": self.run_regression(),
        }


_service: Optional[QualityStore] = None
_service_lock = threading.Lock()


def get_service() -> QualityStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = QualityStore()
    return _service


def set_service(service: Optional[QualityStore]) -> None:
    global _service
    _service = service


__all__ = ["QualityCase", "QualityStore", "get_service", "set_service"]
