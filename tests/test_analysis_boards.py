"""Analysis boards — Alma-style kanban for analyst tasks."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.boards.analysis_board import BoardStore


@pytest.fixture()
def store(tmp_path: Path) -> BoardStore:
    return BoardStore(path=tmp_path / "boards.json")


def test_board_crud_and_counts(store: BoardStore):
    board = store.create_board("经营分析", description="周度经营任务", parallel=2)
    assert board.id.startswith("b_")
    assert store.get_board(board.id).name == "经营分析"

    c1 = store.add_card(board.id, "各区域营收", body="按区域汇总")
    c2 = store.add_card(board.id, "渠道订单量")
    assert c1.column == "todo" and c2.column == "todo"

    moved = store.update_card(c1.id, column="review")
    assert moved.column == "review"
    assert any(h.get("event") == "moved" for h in moved.history)

    fresh = store.get_board(board.id)
    assert store.counts(fresh)["todo"] == 1
    assert store.counts(fresh)["review"] == 1

    assert store.delete_card(c2.id) is True
    assert store.delete_board(board.id) is True
    assert store.get_board(board.id) is None


def test_card_run_moves_to_review_with_report(store: BoardStore, monkeypatch, tmp_path: Path):
    from app.config import get_settings
    from app.core.memory import short_term
    from app.infrastructure.llm.router import reset_llm

    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()

    board = store.create_board("自动分析")
    card = store.add_card(board.id, "各区域营收")
    started = store.run_card(card.id, wait=True)
    assert started is not None
    assert started.status == "running"

    done = store.get_card(card.id)
    assert done is not None
    assert done.column == "review"
    assert done.status == "done"
    assert done.session_id
    assert done.last_reply
    assert any(h.get("event") == "finished" for h in done.history)

    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def test_boards_api_crud(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.boards as boards_route
    import app.main as main

    svc = BoardStore(path=tmp_path / "api_boards.json")
    monkeypatch.setattr(boards_route, "get_service", lambda: svc)

    with TestClient(main.app) as c:
        r = c.post("/api/v1/boards", json={"name": "API 任务板", "parallel": 1})
        assert r.status_code == 201, r.text
        board_id = r.json()["board"]["id"]

        r = c.post(f"/api/v1/boards/{board_id}/cards", json={"title": "各区域营收"})
        assert r.status_code == 201, r.text
        card_id = r.json()["card"]["id"]

        r = c.get(f"/api/v1/boards/{board_id}")
        assert r.status_code == 200
        assert len(r.json()["cards"]) == 1

        r = c.patch(f"/api/v1/boards/cards/{card_id}", json={"column": "done"})
        assert r.status_code == 200
        assert r.json()["card"]["column"] == "done"

        r = c.delete(f"/api/v1/boards/cards/{card_id}")
        assert r.status_code == 200
        assert c.get(f"/api/v1/boards/{board_id}").json()["cards"] == []
