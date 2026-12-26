"""Online quality loop — feedback/corrections → eval set → regression gate."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, new_id, now
from ..alma.sqlite_store import SqliteJsonStore

_DEFAULT_PATH = Path("data") / "alma.db"


class QualityCase(BaseModel):
    id: str = ""
    session_id: str = ""
    source: str = "feedback"  # feedback | correction | manual
    rating: int = -1
    comment: str = ""
    correction: str = ""
    report_snippet: str = ""
    status: str = "open"  # open | in_eval | resolved
    tenant: str = ""
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


class QualityStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="quality")

    def _load(self) -> list[QualityCase]:
        try:
            data = self._db.load({"version": 1, "cases": []})
            if isinstance(data, dict):
                data = data.get("cases", [])
            return [QualityCase.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, rows: list[QualityCase]) -> None:
        self._db.save({"version": 1, "cases": [r.model_dump() for r in rows]})

    def list_cases(self, status: str | None = None, tenant: str | None = None) -> list[QualityCase]:
        with self._lock:
            rows = self._load()
        if status:
            rows = [r for r in rows if r.status == status]
        if tenant:
            rows = [r for r in rows if (r.tenant or "default") == tenant]
        return rows

    def add_case(self, data: dict[str, Any], *, tenant: str = "") -> QualityCase:
        case = QualityCase.model_validate(data)
        if tenant and not case.tenant:
            case.tenant = tenant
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

    def build_eval_set(self, tenant: str | None = None) -> list[dict[str, Any]]:
        cases = self.list_cases(tenant=tenant)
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

    def run_regression(self, *, threshold: float = 0.8, tenant: str | None = None) -> dict[str, Any]:
        cases = self.list_cases(tenant=tenant)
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

    def run_eval_regression(
        self,
        *,
        mode: str = "mock",
        ids: list[str] | None = None,
        threshold: float = 0.8,
        tenant: str | None = None,
    ) -> dict[str, Any]:
        """Run the real eval runner and compare its pass rate to a gate."""
        from ...eval.runner import evaluate

        report = evaluate(mode=mode, ids=ids)
        metrics = report.get("metrics") or {}
        pass_rate = float(metrics.get("pass_rate") or 0.0)
        gates = report.get("gates") or {}
        gates_ok = all(bool(g.get("passed", True)) for g in gates.values() if isinstance(g, dict))
        return {
            "mode": mode,
            "cases": int(report.get("cases") or 0),
            "pass_rate": pass_rate,
            "threshold": threshold,
            "passed": bool(pass_rate >= threshold and gates_ok),
            "gates_ok": gates_ok,
            "metrics": metrics,
            "gates": gates,
            "quality_cases": len(self.list_cases(tenant=tenant)),
        }

    def export_eval_set(self, path: str | Path | None = None, tenant: str | None = None) -> dict[str, Any]:
        rows = self.build_eval_set(tenant=tenant)
        target = Path(path) if path else Path("data") / "quality" / "eval_set.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""), encoding="utf-8")
        return {"path": str(target), "count": len(rows)}

    def stats(self, tenant: str | None = None) -> dict[str, Any]:
        cases = self.list_cases(tenant=tenant)
        by_status: dict[str, int] = {}
        by_source: dict[str, int] = {}
        for c in cases:
            by_status[c.status] = by_status.get(c.status, 0) + 1
            by_source[c.source] = by_source.get(c.source, 0) + 1
        return {
            "total": len(cases),
            "by_status": by_status,
            "by_source": by_source,
            "regression": self.run_regression(tenant=tenant),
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
