"""Reviewer — an independent quality gate for analysis cards.

Inspired by Alma's Legion roles (Commander / Engineer / Reviewer / Scout) and
formations. The reviewer inspects a finished card's report before a person
accepts it: evidence, provenance, conclusion and statistical rigor. A failed
review sends the card back to ``doing`` with concrete questions.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, new_id, now
from ..alma.sqlite_store import SqliteJsonStore

_DEFAULT_PATH = Path("data") / "alma.db"

_EVIDENCE_RE = re.compile(r"(\d|%|SELECT\b|来源|证据|数据|图表|表\s*\||\|.*\|)", re.IGNORECASE)
_CONCLUSION_RE = re.compile(r"(结论|建议|因此|综上|判断|行动|风险|洞察|趋势)", re.IGNORECASE)
_PROVENANCE_RE = re.compile(r"(溯源|来源|数据源|sql|SELECT|证据|表|字段|口径)", re.IGNORECASE)
_RIGOR_RE = re.compile(r"(样本|置信|显著|同比|环比|中位数|均值|分布|异常|口径|区间|方差)", re.IGNORECASE)


class ReviewRecord(BaseModel):
    id: str
    card_id: str
    passed: bool
    score: int = 0
    checks: list[dict[str, Any]] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    summary: str = ""
    tenant: str = ""
    created_at: float = Field(default_factory=now)


class ReviewStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="reviews")

    def _load(self) -> list[ReviewRecord]:
        try:
            data = self._db.load({"version": 1, "reviews": []})
            if isinstance(data, dict):
                data = data.get("reviews", [])
            return [ReviewRecord.model_validate(r) for r in data]
        except Exception:
            return []

    def _save(self, rows: list[ReviewRecord]) -> None:
        self._db.save({"version": 1, "reviews": [r.model_dump() for r in rows]})

    def add(self, record: ReviewRecord | dict[str, Any]) -> ReviewRecord:
        rec = record if isinstance(record, ReviewRecord) else ReviewRecord.model_validate(record)
        with self._lock:
            rows = self._load()
            rows.append(rec)
            self._save(rows[-500:])
        return rec

    def list(self, *, card_id: str | None = None, limit: int = 100, tenant: str | None = None) -> list[ReviewRecord]:
        with self._lock:
            rows = self._load()
        if card_id:
            rows = [r for r in rows if r.card_id == card_id]
        if tenant:
            rows = [r for r in rows if (r.tenant or "default") == tenant]
        rows.reverse()
        return rows[: max(1, min(500, int(limit or 100)))]

    def latest(self, card_id: str) -> Optional[ReviewRecord]:
        rows = self.list(card_id=card_id, limit=1)
        return rows[0] if rows else None

    def stats(self, tenant: str | None = None) -> dict[str, Any]:
        rows = self.list(limit=500, tenant=tenant)
        total = len(rows)
        passed = sum(1 for r in rows if r.passed)
        scores = [r.score for r in rows]
        return {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "pass_rate": round(passed / total, 3) if total else 0.0,
            "avg_score": round(sum(scores) / len(scores), 1) if scores else 0.0,
            "recent": [r.model_dump() for r in rows[:10]],
        }


def _check(name: str, passed: bool, detail: str, *, required: bool = True) -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail, "required": required}


def evaluate_report(card: Any) -> dict[str, Any]:
    report = str(getattr(card, "report", "") or getattr(card, "last_reply", "") or "")
    error = str(getattr(card, "error", "") or "")
    checks = [
        _check("no_error", not error, "无运行错误" if not error else f"存在错误：{error[:120]}"),
        _check("has_report", bool(report.strip()), "报告非空" if report.strip() else "报告为空"),
        _check(
            "has_evidence",
            bool(_EVIDENCE_RE.search(report)),
            "包含数字/表格/SQL 等可验证证据" if _EVIDENCE_RE.search(report) else "缺少可验证证据（数字、表格或 SQL）",
        ),
        _check(
            "has_provenance",
            bool(_PROVENANCE_RE.search(report)),
            "包含数据来源/口径/溯源信息" if _PROVENANCE_RE.search(report) else "缺少数据来源、口径或溯源说明",
        ),
        _check(
            "has_conclusion",
            bool(_CONCLUSION_RE.search(report)),
            "包含明确结论或建议" if _CONCLUSION_RE.search(report) else "缺少明确结论或行动建议",
        ),
        _check(
            "statistical_rigor",
            bool(_RIGOR_RE.search(report)) or len(report) >= 200,
            "包含统计严谨性说明" if (_RIGOR_RE.search(report) or len(report) >= 200) else "建议补充样本量、口径或对比基准",
            required=False,
        ),
    ]
    passed_required = all(c["passed"] for c in checks if c["required"])
    score = round(100 * sum(1 for c in checks if c["passed"]) / len(checks))
    questions: list[str] = []
    for c in checks:
        if c["passed"]:
            continue
        if c["name"] == "has_evidence":
            questions.append("请补充可验证证据：关键数字、数据表或 SQL。")
        elif c["name"] == "has_provenance":
            questions.append("请补充数据来源、指标口径或溯源说明。")
        elif c["name"] == "has_conclusion":
            questions.append("请给出明确结论与行动建议。")
        elif c["name"] == "no_error":
            questions.append("请先修复运行错误后重新分析。")
        elif c["name"] == "has_report":
            questions.append("报告为空，请重新运行分析。")
        elif c["name"] == "statistical_rigor":
            questions.append("建议补充样本量、对比基准或统计口径说明。")
    summary = "审查通过" if passed_required else "审查未通过：" + "；".join(questions)
    return {
        "id": new_id("rvw"),
        "card_id": getattr(card, "id", ""),
        "passed": passed_required,
        "score": score,
        "checks": checks,
        "questions": questions,
        "summary": summary,
        "created_at": now(),
    }


def review_card(
    card_id: str,
    *,
    board_store: Any | None = None,
    review_store: Any | None = None,
    enforce: bool = True,
) -> Optional[dict[str, Any]]:
    if board_store is None:
        from ..boards.analysis_board import get_service as get_board_service

        board_store = get_board_service()
    card = board_store.get_card(card_id)
    if card is None:
        return None
    result = evaluate_report(card)
    board_store.attach_review(card_id, result, enforce=enforce)
    (review_store or get_service()).add(result)
    try:
        from ..rearview.ledger import get_service as get_rearview

        get_rearview().record(
            chain=["turn", "task", "review"],
            mark="✓" if result["passed"] else "!",
            kind="review",
            thread_id=getattr(card, "session_id", ""),
        )
    except Exception:
        pass
    return result


_service: Optional[ReviewStore] = None
_service_lock = threading.Lock()


def get_service() -> ReviewStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = ReviewStore()
    return _service


def set_service(service: Optional[ReviewStore]) -> None:
    global _service
    _service = service


__all__ = [
    "ReviewRecord",
    "ReviewStore",
    "evaluate_report",
    "get_service",
    "review_card",
    "set_service",
]
