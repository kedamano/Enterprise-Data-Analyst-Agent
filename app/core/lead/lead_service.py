"""Lead — an analysis supervisor that directs work instead of doing it.

Inspired by Alma's ``docs/lead.md``. A lead takes a business goal, splits it
into 3–5 analysis threads (cards on an analysis board), lets the board run
them, and reports one digest grouped by who has to act:

- ``needs_you``: cards waiting for a person's clarification or review;
- ``finished``: cards in ``review`` / ``done``;
- ``running``: cards in ``todo`` / ``doing``.

The lead itself never queries data. It only decomposes, routes, waits and
summarises — the actual analysis runs in the board's cards.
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


class LeadThread(BaseModel):
    card_id: str
    n: int
    title: str
    brief: str = ""
    state: str = "todo"  # todo | running | doing | review | done | needs_you | error
    last_reply: str = ""
    needs_you: bool = False
    error: str = ""
    updated_at: float = Field(default_factory=now)


class Lead(BaseModel):
    id: str
    title: str
    goal: str
    active: bool = True
    board_id: str = ""
    status: str = "todo"
    plan_status: str = "draft"  # draft | confirmed
    plan_source: str = "rules"  # rules | llm
    threads: list[LeadThread] = Field(default_factory=list)
    digest: str = ""
    tenant: str = ""
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


def decompose_goal(goal: str, *, max_threads: int = 5) -> list[str]:
    """Deterministically split a goal into 3–5 analysis threads.

    Explicit lists (newlines / semicolons / numbered items) are respected.
    A single sentence gets the standard analyst angles: trend, structure,
    anomaly, conclusion.
    """
    text = (goal or "").strip()
    if not text:
        return []
    parts: list[str] = []
    for line in re.split(r"[\n;；]+", text):
        item = re.sub(r"^\s*(?:\d+[.、)]|[-*•])\s*", "", line).strip()
        if item:
            parts.append(item)
    if len(parts) >= 2:
        return parts[:max_threads]
    return [
        f"{text}：核心指标与趋势",
        f"{text}：结构与对比分析",
        f"{text}：异常与原因初探",
        f"{text}：结论与行动建议",
    ][:max_threads]


def decompose_goal_llm(goal: str, *, max_threads: int = 5) -> list[str]:
    """Ask the configured LLM for analysis threads; fall back to rules on any error."""
    text = (goal or "").strip()
    if not text:
        return []
    try:
        from ...infrastructure.llm.router import get_llm

        raw = get_llm().complete(
            "你是企业数据分析主管。把经营问题拆成 3–5 个可独立执行的分析线程。"
            "只返回 JSON：{\"threads\": [\"线程标题\", ...]}。",
            f"经营问题：{text}",
            stage="planner",
            json_mode=True,
        )
        data = json.loads(raw)
        items = data.get("threads") if isinstance(data, dict) else data
        if isinstance(data, dict) and not items and isinstance(data.get("steps"), list):
            items = [str(s.get("objective") or s.get("action") or "") for s in data["steps"] if isinstance(s, dict)]
        if isinstance(items, list):
            clean = [str(x).strip() for x in items if str(x).strip()]
            if clean:
                return clean[:max_threads]
    except Exception:
        pass
    return decompose_goal(text, max_threads=max_threads)


def _thread_state(card: Any) -> str:
    if getattr(card, "needs_you", False):
        return "needs_you"
    if getattr(card, "status", "") == "error":
        return "error"
    column = getattr(card, "column", "todo")
    if column == "done":
        return "done"
    if column == "review":
        return "review"
    if getattr(card, "status", "") == "running":
        return "running"
    if column == "doing":
        return "doing"
    return "todo"


def _build_digest(lead: Lead) -> str:
    needs = [t for t in lead.threads if t.state == "needs_you" or t.needs_you]
    finished = [t for t in lead.threads if t.state in ("review", "done")]
    running = [t for t in lead.threads if t not in needs and t not in finished]
    lines = [f"主管汇总：{lead.title}", f"目标：{lead.goal}", ""]
    if needs:
        lines.append("## 需要你确认")
        for t in needs:
            detail = t.last_reply or t.error or "等待你的回答"
            lines.append(f"- {t.title}：{detail}")
        lines.append("")
    if finished:
        lines.append("## 已完成")
        for t in finished:
            detail = t.last_reply or "分析已完成，等待验收"
            lines.append(f"- {t.title}：{detail}")
        lines.append("")
    if running:
        lines.append("## 进行中")
        for t in running:
            lines.append(f"- {t.title}（{t.state}）")
        lines.append("")
    if not lead.threads:
        lines.append("暂无任务。")
    return "\n".join(lines).strip()


class LeadStore:
    def __init__(self, path: str | Path | None = None, board_store: Any | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._board_store = board_store
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="leads")

    @property
    def board_store(self):
        if self._board_store is None:
            from ..boards.analysis_board import get_service as get_board_service

            self._board_store = get_board_service()
        return self._board_store

    def _load(self) -> list[Lead]:
        try:
            data = self._db.load({"version": 1, "leads": []})
            if isinstance(data, dict):
                data = data.get("leads", [])
            return [Lead.model_validate(x) for x in data]
        except Exception:
            return []

    def _save(self, leads: list[Lead]) -> None:
        self._db.save({"version": 1, "leads": [x.model_dump() for x in leads]})

    def _sync(self, lead: Lead) -> Lead:
        board = self.board_store.get_board(lead.board_id) if lead.board_id else None
        if board is None:
            lead.threads = []
            lead.status = "todo"
            lead.digest = _build_digest(lead)
            return lead
        threads: list[LeadThread] = []
        for idx, card in enumerate(board.cards, start=1):
            threads.append(
                LeadThread(
                    card_id=card.id,
                    n=idx,
                    title=card.title,
                    brief=card.body,
                    state=_thread_state(card),
                    last_reply=card.last_reply,
                    needs_you=card.needs_you,
                    error=card.error,
                    updated_at=card.updated_at,
                )
            )
        lead.threads = threads
        states = {t.state for t in threads}
        if "needs_you" in states:
            lead.status = "needs_you"
        elif threads and all(t.state == "done" for t in threads):
            lead.status = "done"
        elif "review" in states:
            lead.status = "review"
        elif states & {"running", "doing"}:
            lead.status = "running"
        else:
            lead.status = "todo"
        lead.digest = _build_digest(lead)
        lead.updated_at = now()
        return lead

    def list_leads(self, tenant: str | None = None) -> list[Lead]:
        with self._lock:
            leads = self._load()
            for i, lead in enumerate(leads):
                leads[i] = self._sync(lead)
            if leads:
                self._save(leads)
            if tenant:
                leads = [x for x in leads if (x.tenant or "default") == tenant]
            return leads

    def get_lead(self, lead_id: str, tenant: str | None = None) -> Optional[Lead]:
        with self._lock:
            leads = self._load()
            for i, lead in enumerate(leads):
                if lead.id != lead_id and lead.title != lead_id:
                    continue
                if tenant and (lead.tenant or "default") != tenant:
                    return None
                lead = self._sync(lead)
                leads[i] = lead
                self._save(leads)
                return lead
            return None

    def create_lead(
        self,
        title: str,
        goal: str,
        *,
        parallel: int = 2,
        auto_run: bool = False,
        review_mode: str = "final",
        formation: str = "pincer",
        use_llm: bool = True,
        confirm: bool = False,
        tenant: str = "",
    ) -> Lead:
        title = (title or "").strip() or "分析主管"
        goal = (goal or "").strip()
        if not goal:
            raise ValueError("goal is required")
        items = decompose_goal_llm(goal) if use_llm else decompose_goal(goal)
        source = "llm" if use_llm and items != decompose_goal(goal) else "rules"
        if not items:
            raise ValueError("goal is required")
        lead_id = new_id("lead")
        board = self.board_store.create_board(
            f"主管：{title}",
            description=goal,
            parallel=max(1, min(20, int(parallel or 2))),
            auto_run=bool(auto_run),
            formation=formation,
            review_mode=review_mode,
            lead_id=lead_id,
            tenant=tenant,
        )
        for item in items:
            self.board_store.add_card(board.id, item, body=f"来自主管目标：{goal}")
        lead = Lead(
            id=lead_id,
            title=title,
            goal=goal,
            board_id=board.id,
            plan_status="confirmed" if confirm else "draft",
            plan_source=source,
            tenant=tenant,
        )
        lead = self._sync(lead)
        with self._lock:
            leads = self._load()
            leads.append(lead)
            self._save(leads)
        if auto_run and confirm:
            self.board_store.kick_auto(board.id)
        return lead

    def confirm_lead(self, lead_id: str, items: list[str] | None = None) -> Optional[Lead]:
        """Human confirmation gate: optionally edit threads, then allow auto-run."""
        lead = self.get_lead(lead_id)
        if lead is None:
            return None
        board = self.board_store.get_board(lead.board_id) if lead.board_id else None
        if board is not None and items is not None:
            clean = [str(x).strip() for x in items if str(x).strip()][:5]
            if not clean:
                raise ValueError("at least one thread is required")
            existing = list(board.cards)
            for idx, title in enumerate(clean):
                if idx < len(existing):
                    self.board_store.update_card(existing[idx].id, title=title)
                else:
                    self.board_store.add_card(board.id, title, body=f"来自主管目标：{lead.goal}")
            for extra in existing[len(clean):]:
                self.board_store.delete_card(extra.id)
        with self._lock:
            leads = self._load()
            for i, item in enumerate(leads):
                if item.id != lead.id:
                    continue
                item.plan_status = "confirmed"
                item.updated_at = now()
                leads[i] = item
                self._save(leads)
                break
        if board is not None and board.auto_run:
            self.board_store.kick_auto(board.id)
        return self.get_lead(lead.id)

    def answer_thread(self, lead_id: str, card_id: str, answer: str) -> Optional[Lead]:
        lead = self.get_lead(lead_id)
        if lead is None:
            return None
        self.board_store.answer_card(card_id, answer)
        return self.get_lead(lead_id)

    def run_thread(self, lead_id: str, card_id: str, *, wait: bool = False) -> Optional[Lead]:
        lead = self.get_lead(lead_id)
        if lead is None:
            return None
        self.board_store.run_card(card_id, wait=wait)
        return self.get_lead(lead_id)

    def delete_lead(self, lead_id: str) -> bool:
        with self._lock:
            leads = self._load()
            target = next((x for x in leads if x.id == lead_id or x.title == lead_id), None)
            if target is None:
                return False
            kept = [x for x in leads if x.id != target.id]
            self._save(kept)
        if target.board_id:
            try:
                self.board_store.delete_board(target.board_id)
            except Exception:
                pass
        return True


_service: Optional[LeadStore] = None
_service_lock = threading.Lock()


def get_service() -> LeadStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = LeadStore()
    return _service


def set_service(service: Optional[LeadStore]) -> None:
    global _service
    _service = service


__all__ = [
    "Lead",
    "LeadStore",
    "LeadThread",
    "decompose_goal",
    "get_service",
    "set_service",
]
