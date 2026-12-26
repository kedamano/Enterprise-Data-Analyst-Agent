"""Analysis boards — Alma-style kanban for analyst tasks.

A board is a list of analysis tasks (cards) in four fixed columns:
``todo`` / ``doing`` / ``review`` / ``done``. Starting a card runs the
existing analysis pipeline in the background and follows it:

- running -> card stays in ``doing`` with ``status=running``;
- CLARIFY -> card stays in ``doing`` with ``needs_you=true`` and the ask;
- FINISH -> card moves to ``review`` with ``last_reply`` and full report;
- ERROR/FAILED -> card stays in ``doing`` with ``status=error``.

``done`` and ``todo`` are only set by a person (or auto-run for ``todo``).
Auto-run keeps ``parallel`` cards in ``doing`` whenever possible.

Storage is a single JSON file (atomic writes), matching the project's
existing registry discipline. All failures are fail-open: a broken board
file must never take down the analysis pipeline.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..safe_fs import purge_file
from ..alma.sqlite_store import SqliteJsonStore

logger = logging.getLogger("da.boards")

_DEFAULT_PATH = Path("data") / "alma.db"
_COLUMNS = ("todo", "doing", "review", "done")
_MAX_HISTORY = 40
_MAX_REPORT_CHARS = 20000
_MAX_REPLY_CHARS = 600


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _plain_excerpt(text: str, limit: int = _MAX_REPLY_CHARS) -> str:
    """Strip Markdown noise for the card's one-paragraph last reply."""
    import re

    clean = re.sub(r"[#*`>_~]+", "", text or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:limit]


class BoardCard(BaseModel):
    id: str
    title: str
    body: str = ""
    column: Literal["todo", "doing", "review", "done"] = "todo"
    order: int = 0
    session_id: str = ""
    status: str = "idle"  # idle | running | needs_you | done | error
    needs_you: bool = False
    ask: Optional[dict[str, Any]] = None
    last_reply: str = ""
    report: str = ""
    error: str = ""
    review: Optional[dict[str, Any]] = None
    review_status: str = ""  # "" | passed | failed
    review_score: int = 0
    assignee: str = ""
    source: str = ""
    created_at: float = Field(default_factory=_now)
    updated_at: float = Field(default_factory=_now)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    history: list[dict[str, Any]] = Field(default_factory=list)


class Board(BaseModel):
    id: str
    name: str
    description: str = ""
    parallel: int = 1
    auto_run: bool = False
    formation: str = "relay"  # relay | pincer | race | cover
    review_mode: str = "none"  # none | final | step
    lead_id: str = ""
    tenant: str = ""
    cards: list[BoardCard] = Field(default_factory=list)
    created_at: float = Field(default_factory=_now)
    updated_at: float = Field(default_factory=_now)


class BoardStore:
    """JSON-file board store with atomic writes and an in-process runner."""

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="boards")
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="da-board")
        self._running: set[str] = set()

    # -- persistence ------------------------------------------------------- #
    def _load(self) -> list[Board]:
        try:
            data = self._db.load({"version": 1, "boards": []})
            if isinstance(data, dict):
                data = data.get("boards", [])
            return [Board.model_validate(b) for b in data]
        except Exception:
            logger.warning("board store read failed (%s), degrading to empty", self.path, exc_info=True)
            return []

    def _save(self, boards: list[Board]) -> None:
        self._db.save({"version": 1, "boards": [b.model_dump() for b in boards]})

    # -- boards ------------------------------------------------------------ #
    def list_boards(self, tenant: str | None = None) -> list[Board]:
        with self._lock:
            rows = self._load()
        if tenant:
            rows = [b for b in rows if (b.tenant or "default") == tenant]
        return rows

    def get_board(self, board_id: str, tenant: str | None = None) -> Optional[Board]:
        with self._lock:
            for b in self._load():
                if b.id == board_id or b.name == board_id:
                    if tenant and (b.tenant or "default") != tenant:
                        return None
                    return b
            return None

    def create_board(
        self,
        name: str,
        description: str = "",
        parallel: int = 1,
        auto_run: bool = False,
        formation: str = "relay",
        review_mode: str = "none",
        lead_id: str = "",
        tenant: str = "",
    ) -> Board:
        name = (name or "").strip()
        if not name:
            raise ValueError("board name is required")
        with self._lock:
            boards = self._load()
            board = Board(
                id=_new_id("b"),
                name=name,
                description=description or "",
                parallel=max(0, min(20, int(parallel or 0))),
                auto_run=bool(auto_run),
                formation=formation if formation in ("relay", "pincer", "race", "cover") else "relay",
                review_mode=review_mode if review_mode in ("none", "final", "step") else "none",
                lead_id=lead_id or "",
                tenant=tenant or "",
            )
            boards.append(board)
            self._save(boards)
            return board

    def update_board(self, board_id: str, **patch: Any) -> Optional[Board]:
        with self._lock:
            boards = self._load()
            for i, b in enumerate(boards):
                if b.id != board_id and b.name != board_id:
                    continue
                if "name" in patch and patch["name"]:
                    b.name = str(patch["name"]).strip()
                if "description" in patch and patch["description"] is not None:
                    b.description = str(patch["description"])
                if "parallel" in patch and patch["parallel"] is not None:
                    b.parallel = max(0, min(20, int(patch["parallel"])))
                if "auto_run" in patch and patch["auto_run"] is not None:
                    b.auto_run = bool(patch["auto_run"])
                if "formation" in patch and patch["formation"] in ("relay", "pincer", "race", "cover"):
                    b.formation = patch["formation"]
                if "review_mode" in patch and patch["review_mode"] in ("none", "final", "step"):
                    b.review_mode = patch["review_mode"]
                if "lead_id" in patch and patch["lead_id"] is not None:
                    b.lead_id = str(patch["lead_id"])
                b.updated_at = _now()
                boards[i] = b
                self._save(boards)
                if b.auto_run and b.parallel > 0:
                    self._maybe_autostart(b.id)
                return b
            return None

    def delete_board(self, board_id: str) -> bool:
        with self._lock:
            boards = self._load()
            kept = [b for b in boards if b.id != board_id and b.name != board_id]
            if len(kept) == len(boards):
                return False
            self._save(kept)
            return True

    # -- cards ------------------------------------------------------------- #
    def add_card(
        self,
        board_id: str,
        title: str,
        body: str = "",
        column: str = "todo",
        assignee: str = "",
        source: str = "",
    ) -> Optional[BoardCard]:
        title = (title or "").strip()
        if not title:
            raise ValueError("card title is required")
        if column not in _COLUMNS:
            column = "todo"
        with self._lock:
            boards = self._load()
            for b in boards:
                if b.id != board_id and b.name != board_id:
                    continue
                order = sum(1 for c in b.cards if c.column == column)
                card = BoardCard(
                    id=_new_id("c"),
                    title=title,
                    body=body or "",
                    column=column,  # type: ignore[arg-type]
                    order=order,
                    assignee=assignee or "",
                    source=source or "",
                    history=[{"at": _now(), "event": "created", "to": column}],
                )
                b.cards.append(card)
                b.updated_at = _now()
                self._save(boards)
                return card
            return None

    def update_card(self, card_id: str, **patch: Any) -> Optional[BoardCard]:
        with self._lock:
            boards = self._load()
            for b in boards:
                for i, c in enumerate(b.cards):
                    if c.id != card_id:
                        continue
                    old_col = c.column
                    if "title" in patch and patch["title"]:
                        c.title = str(patch["title"]).strip()
                    if "body" in patch and patch["body"] is not None:
                        c.body = str(patch["body"])
                    if "report" in patch and patch["report"] is not None:
                        c.report = str(patch["report"])
                    if "last_reply" in patch and patch["last_reply"] is not None:
                        c.last_reply = str(patch["last_reply"])
                    if "assignee" in patch and patch["assignee"] is not None:
                        c.assignee = str(patch["assignee"])
                    if "source" in patch and patch["source"] is not None:
                        c.source = str(patch["source"])
                    if "column" in patch and patch["column"] in _COLUMNS:
                        c.column = patch["column"]
                    if "order" in patch and patch["order"] is not None:
                        c.order = int(patch["order"])
                    if c.column != old_col:
                        c.history.append(
                            {"at": _now(), "event": "moved", "from": old_col, "to": c.column}
                        )
                        c.history = c.history[-_MAX_HISTORY:]
                    c.updated_at = _now()
                    b.cards[i] = c
                    b.updated_at = _now()
                    self._save(boards)
                    return c
            return None

    def delete_card(self, card_id: str) -> bool:
        with self._lock:
            boards = self._load()
            changed = False
            for b in boards:
                before = len(b.cards)
                b.cards = [c for c in b.cards if c.id != card_id]
                if len(b.cards) != before:
                    changed = True
                    b.updated_at = _now()
            if changed:
                self._save(boards)
            return changed

    # -- execution --------------------------------------------------------- #
    def run_card(self, card_id: str, *, wait: bool = False) -> Optional[BoardCard]:
        """Start a card's analysis. Background by default; ``wait=True`` for tests."""
        with self._lock:
            boards = self._load()
            target: Optional[BoardCard] = None
            board_id = ""
            for b in boards:
                for c in b.cards:
                    if c.id != card_id:
                        continue
                    if c.id in self._running:
                        return c
                    c.column = "doing"
                    c.status = "running"
                    c.needs_you = False
                    c.ask = None
                    c.error = ""
                    c.review = None
                    c.review_status = ""
                    c.review_score = 0
                    c.started_at = _now()
                    c.finished_at = None
                    c.updated_at = _now()
                    c.history.append({"at": _now(), "event": "started"})
                    c.history = c.history[-_MAX_HISTORY:]
                    b.updated_at = _now()
                    target = c
                    board_id = b.id
                    self._running.add(c.id)
                    self._save(boards)
                    break
                if target:
                    break
            if target is None:
                return None
            snapshot = target.model_copy(deep=True)

        if wait:
            self._execute_card(board_id, snapshot)
        else:
            self._executor.submit(self._execute_card, board_id, snapshot)
        return snapshot

    def _execute_card(self, board_id: str, card: BoardCard) -> None:
        query = f"{card.title}\n\n{card.body}".strip() if card.body else card.title
        session_id = card.session_id or f"board_{board_id}_{card.id}"
        try:
            from ..agents.data_analyst.graph import run_analysis

            state = run_analysis(session_id, query)
            status = getattr(state, "status", "ERROR")
            report = getattr(state, "report", "") or ""
            clarification = (getattr(state, "metadata", None) or {}).get("clarification")
            error = getattr(state, "error", None) or ""
        except Exception as exc:  # noqa: BLE001 — board runner must never crash
            logger.warning("board card %s analysis failed: %s", card.id, exc, exc_info=True)
            status = "ERROR"
            report = ""
            clarification = None
            error = f"{type(exc).__name__}: {exc}"

        review_mode = "none"
        with self._lock:
            boards = self._load()
            for b in boards:
                if b.id != board_id:
                    continue
                review_mode = b.review_mode
                for i, c in enumerate(b.cards):
                    if c.id != card.id:
                        continue
                    c.session_id = session_id
                    c.updated_at = _now()
                    c.finished_at = _now()
                    if status == "FINISH":
                        c.column = "review"
                        c.status = "done"
                        c.needs_you = False
                        c.ask = None
                        c.error = ""
                        c.report = report[:_MAX_REPORT_CHARS]
                        c.last_reply = _plain_excerpt(report)
                        c.history.append({"at": _now(), "event": "finished", "to": "review"})
                    elif status == "CLARIFY":
                        c.column = "doing"
                        c.status = "needs_you"
                        c.needs_you = True
                        c.ask = clarification if isinstance(clarification, dict) else None
                        c.last_reply = "需要你确认口径或维度后才能继续。"
                        c.history.append({"at": _now(), "event": "needs_you"})
                    else:
                        c.column = "doing"
                        c.status = "error"
                        c.needs_you = True
                        c.error = error[:1000]
                        c.last_reply = error[:200] or "分析失败"
                        c.history.append({"at": _now(), "event": "error", "note": c.error[:200]})
                    c.history = c.history[-_MAX_HISTORY:]
                    b.cards[i] = c
                    b.updated_at = _now()
                    break
                self._save(boards)
                break
            self._running.discard(card.id)

        self._record_footprint(
            chain=["turn", "task", "provider"],
            mark="✓" if status == "FINISH" else ("!" if status not in ("CLARIFY",) else "?"),
            kind="board",
            thread_id=session_id,
        )
        if status == "FINISH" and review_mode in ("final", "step"):
            try:
                from ..reviewer.reviewer import review_card

                review_card(card.id, board_store=self)
            except Exception:  # noqa: BLE001 — review must never crash the runner
                logger.warning("auto review failed for card %s", card.id, exc_info=True)
        self._maybe_autostart(board_id)

    def _effective_parallel(self, board: Board) -> int:
        if board.formation in ("relay", "cover"):
            return min(1, board.parallel)
        return board.parallel

    def _maybe_autostart(self, board_id: str) -> None:
        to_start: list[str] = []
        with self._lock:
            boards = self._load()
            for b in boards:
                if b.id != board_id or not b.auto_run or b.parallel <= 0:
                    continue
                parallel = self._effective_parallel(b)
                doing = sum(1 for c in b.cards if c.column == "doing" and c.status == "running")
                slots = max(0, parallel - doing)
                if slots <= 0:
                    continue
                todo = sorted(
                    [c for c in b.cards if c.column == "todo"],
                    key=lambda c: (c.order, c.created_at),
                )
                for c in todo[:slots]:
                    c.column = "doing"
                    c.status = "running"
                    c.needs_you = False
                    c.ask = None
                    c.error = ""
                    c.started_at = _now()
                    c.finished_at = None
                    c.updated_at = _now()
                    c.history.append({"at": _now(), "event": "started", "note": "auto-run"})
                    c.history = c.history[-_MAX_HISTORY:]
                    self._running.add(c.id)
                    to_start.append(c.id)
                if to_start:
                    b.updated_at = _now()
                    self._save(boards)
                break
        for card_id in to_start:
            card = self.get_card(card_id)
            if card:
                self._executor.submit(self._execute_card, board_id, card)

    def kick_auto(self, board_id: str) -> None:
        """Public trigger for auto-run after cards are added or board is enabled."""
        self._maybe_autostart(board_id)

    def attach_review(self, card_id: str, review: dict[str, Any], *, enforce: bool = True) -> Optional[BoardCard]:
        """Attach a reviewer result; failed reviews send the card back to doing."""
        with self._lock:
            boards = self._load()
            for b in boards:
                for i, c in enumerate(b.cards):
                    if c.id != card_id:
                        continue
                    passed = bool(review.get("passed"))
                    c.review = review
                    c.review_status = "passed" if passed else "failed"
                    c.review_score = int(review.get("score") or 0)
                    c.updated_at = _now()
                    if passed:
                        if c.column == "doing" and c.report:
                            c.column = "review"
                            c.status = "done"
                            c.needs_you = False
                            c.ask = None
                        c.history.append({"at": _now(), "event": "review_passed", "score": c.review_score})
                    elif enforce:
                        c.column = "doing"
                        c.status = "needs_you"
                        c.needs_you = True
                        questions = review.get("questions") or ["审查未通过，请根据审查意见修改后重跑"]
                        c.ask = {"questions": questions, "review": review}
                        c.history.append({"at": _now(), "event": "review_failed", "score": c.review_score})
                    c.history = c.history[-_MAX_HISTORY:]
                    b.cards[i] = c
                    b.updated_at = _now()
                    self._save(boards)
                    return c
            return None

    def _record_footprint(self, *, chain: list[str], mark: str, kind: str, thread_id: str = "") -> None:
        try:
            from ..rearview.ledger import get_service as get_rearview

            get_rearview().record(chain=chain, mark=mark, kind=kind, thread_id=thread_id)
        except Exception:  # noqa: BLE001 — audit ledger is fail-open
            logger.debug("rearview record skipped", exc_info=True)

    def board_of_card(self, card_id: str) -> Optional[Board]:
        with self._lock:
            for b in self._load():
                if any(c.id == card_id for c in b.cards):
                    return b
            return None

    def get_card(self, card_id: str) -> Optional[BoardCard]:
        with self._lock:
            for b in self._load():
                for c in b.cards:
                    if c.id == card_id:
                        return c
            return None

    def answer_card(self, card_id: str, answer: str) -> Optional[BoardCard]:
        """Answer a needs_you clarification and rerun the card with the answer."""
        answer = (answer or "").strip()
        if not answer:
            raise ValueError("answer is required")
        card = self.get_card(card_id)
        if card is None:
            return None
        with self._lock:
            boards = self._load()
            for b in boards:
                for c in b.cards:
                    if c.id != card_id:
                        continue
                    c.body = f"{c.body}\n\n针对上一轮提问的回答：{answer}".strip()
                    c.needs_you = False
                    c.ask = None
                    c.review = None
                    c.review_status = ""
                    c.review_score = 0
                    c.updated_at = _now()
                    b.updated_at = _now()
                    self._save(boards)
                    break
                break
        return self.run_card(card_id)

    def counts(self, board: Board) -> dict[str, int]:
        return {
            "todo": sum(1 for c in board.cards if c.column == "todo"),
            "doing": sum(1 for c in board.cards if c.column == "doing"),
            "review": sum(1 for c in board.cards if c.column == "review"),
            "done": sum(1 for c in board.cards if c.column == "done"),
            "needs_you": sum(1 for c in board.cards if c.needs_you),
        }


_service: Optional[BoardStore] = None
_service_lock = threading.Lock()


def get_service() -> BoardStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = BoardStore()
    return _service


def set_service(service: Optional[BoardStore]) -> None:
    """Test hook: inject a temporary store (pass None to reset)."""
    global _service
    _service = service


__all__ = [
    "Board",
    "BoardCard",
    "BoardStore",
    "get_service",
    "set_service",
]
