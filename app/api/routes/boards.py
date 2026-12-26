"""Analysis boards API — Alma-style kanban for analyst tasks."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...core.boards.analysis_board import get_service

router = APIRouter(prefix="/boards", tags=["boards"])


class BoardCreate(BaseModel):
    name: str = Field(..., min_length=1)
    description: str = ""
    parallel: int = 1
    auto_run: bool = False
    formation: str = "relay"
    review_mode: str = "none"
    lead_id: str = ""


class BoardUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    parallel: Optional[int] = None
    auto_run: Optional[bool] = None
    formation: Optional[str] = None
    review_mode: Optional[str] = None
    lead_id: Optional[str] = None


class CardCreate(BaseModel):
    title: str = Field(..., min_length=1)
    body: str = ""
    column: str = "todo"
    assignee: str = ""
    source: str = ""


class CardUpdate(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    column: Optional[str] = None
    order: Optional[int] = None
    assignee: Optional[str] = None
    source: Optional[str] = None


class CardAnswer(BaseModel):
    answer: str = Field(..., min_length=1)


def _view(board) -> dict[str, Any]:
    svc = get_service()
    return {**board.model_dump(), "counts": svc.counts(board)}


@router.get("")
def list_boards():
    svc = get_service()
    boards = svc.list_boards()
    return {"boards": [_view(b) for b in boards]}


@router.post("", status_code=201)
def create_board(body: BoardCreate):
    svc = get_service()
    try:
        board = svc.create_board(
            body.name,
            description=body.description,
            parallel=body.parallel,
            auto_run=body.auto_run,
            formation=body.formation,
            review_mode=body.review_mode,
            lead_id=body.lead_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"board": _view(board)}


@router.get("/{board_id}/stream")
async def stream_board(board_id: str, max_events: int = Query(default=0, ge=0), interval: float = Query(default=0.5, ge=0.05, le=5.0)):
    svc = get_service()
    if svc.get_board(board_id) is None:
        raise HTTPException(status_code=404, detail="board not found")

    async def gen():
        sent = 0
        while max_events == 0 or sent < max_events:
            board = svc.get_board(board_id)
            if board is None:
                yield "event: close\ndata: {}\n\n"
                break
            payload = {"board": _view(board), "cards": [c.model_dump() for c in board.cards]}
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            sent += 1
            await asyncio.sleep(interval)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{board_id}")
def get_board(board_id: str):
    svc = get_service()
    board = svc.get_board(board_id)
    if board is None:
        raise HTTPException(status_code=404, detail="board not found")
    return {"board": _view(board), "cards": [c.model_dump() for c in board.cards]}


@router.patch("/{board_id}")
def update_board(board_id: str, body: BoardUpdate):
    svc = get_service()
    board = svc.update_board(board_id, **body.model_dump(exclude_none=True))
    if board is None:
        raise HTTPException(status_code=404, detail="board not found")
    return {"board": _view(board)}


@router.delete("/{board_id}")
def delete_board(board_id: str):
    svc = get_service()
    if not svc.delete_board(board_id):
        raise HTTPException(status_code=404, detail="board not found")
    return {"ok": True}


@router.post("/{board_id}/cards", status_code=201)
def add_card(board_id: str, body: CardCreate):
    svc = get_service()
    try:
        card = svc.add_card(
            board_id,
            body.title,
            body=body.body,
            column=body.column,
            assignee=body.assignee,
            source=body.source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if card is None:
        raise HTTPException(status_code=404, detail="board not found")
    return {"card": card.model_dump()}


@router.patch("/cards/{card_id}")
def update_card(card_id: str, body: CardUpdate):
    svc = get_service()
    card = svc.update_card(card_id, **body.model_dump(exclude_none=True))
    if card is None:
        raise HTTPException(status_code=404, detail="card not found")
    return {"card": card.model_dump()}


@router.delete("/cards/{card_id}")
def delete_card(card_id: str):
    svc = get_service()
    if not svc.delete_card(card_id):
        raise HTTPException(status_code=404, detail="card not found")
    return {"ok": True}


@router.post("/cards/{card_id}/run")
def run_card(card_id: str, wait: bool = Query(default=False)):
    svc = get_service()
    card = svc.run_card(card_id, wait=wait)
    if card is None:
        raise HTTPException(status_code=404, detail="card not found")
    return {"card": card.model_dump()}


@router.post("/cards/{card_id}/answer")
def answer_card(card_id: str, body: CardAnswer, wait: bool = Query(default=False)):
    svc = get_service()
    try:
        card = svc.answer_card(card_id, body.answer)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if card is None:
        raise HTTPException(status_code=404, detail="card not found")
    if wait:
        # answer_card already started background; wait for completion for tests
        import time

        for _ in range(200):
            fresh = svc.get_card(card_id)
            if fresh and fresh.status != "running":
                return {"card": fresh.model_dump()}
            time.sleep(0.05)
    return {"card": card.model_dump()}
