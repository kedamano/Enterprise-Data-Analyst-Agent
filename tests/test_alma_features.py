"""Alma-inspired features: Lead, Reviewer, Rearview, Swarm, Plugins, Team."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.boards.analysis_board import BoardStore
from app.core.lead.lead_service import LeadStore, decompose_goal
from app.core.plugins.plugin_system import PluginStore
from app.core.rearview.ledger import RearviewStore
from app.core.reviewer.reviewer import ReviewStore, review_card
from app.core.swarm.swarm import SwarmStore
from app.core.team.workspace import TeamStore


# --------------------------------------------------------------------------- #
# Lead
# --------------------------------------------------------------------------- #
def test_lead_decomposes_goal_and_builds_digest(tmp_path: Path):
    boards = BoardStore(path=tmp_path / "boards.json")
    leads = LeadStore(path=tmp_path / "leads.json", board_store=boards)
    lead = leads.create_lead("周度经营", "分析各区域营收、渠道订单和客户复购", parallel=2, auto_run=False)
    assert lead.id.startswith("lead_")
    assert lead.board_id.startswith("b_")
    assert len(lead.threads) == 4
    assert "主管汇总" in lead.digest
    assert "进行中" in lead.digest

    first = lead.threads[0]
    boards.update_card(first.card_id, column="review")
    boards.attach_review(first.card_id, {"passed": True, "score": 100, "questions": []})
    refreshed = leads.get_lead(lead.id)
    assert refreshed is not None
    assert "已完成" in refreshed.digest
    assert refreshed.status in ("review", "running")

    assert leads.delete_lead(lead.id) is True
    assert leads.get_lead(lead.id) is None


def test_decompose_goal_respects_explicit_list():
    items = decompose_goal("1. 营收趋势\n2. 渠道对比\n3. 复购分析")
    assert items == ["营收趋势", "渠道对比", "复购分析"]


def test_lead_api_crud(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.leads as leads_route
    import app.main as main

    boards = BoardStore(path=tmp_path / "api_boards.json")
    svc = LeadStore(path=tmp_path / "api_leads.json", board_store=boards)
    monkeypatch.setattr(leads_route, "get_service", lambda: svc)

    with TestClient(main.app) as c:
        r = c.post("/api/v1/leads", json={"title": "主管", "goal": "分析营收趋势"})
        assert r.status_code == 201, r.text
        lead_id = r.json()["lead"]["id"]
        assert len(r.json()["lead"]["threads"]) == 4

        r = c.get(f"/api/v1/leads/{lead_id}")
        assert r.status_code == 200
        assert "主管汇总" in r.json()["lead"]["digest"]

        r = c.delete(f"/api/v1/leads/{lead_id}")
        assert r.status_code == 200


# --------------------------------------------------------------------------- #
# Reviewer
# --------------------------------------------------------------------------- #
def test_reviewer_passes_good_report_and_rejects_bad_report(tmp_path: Path):
    boards = BoardStore(path=tmp_path / "boards.json")
    reviews = ReviewStore(path=tmp_path / "reviews.json")
    board = boards.create_board("审查测试")
    card = boards.add_card(board.id, "各区域营收")
    boards.update_card(
        card.id,
        column="review",
        report="结论：华东营收同比增长 12%，数据来源：orders 表，SQL SELECT region, SUM(amount)。建议继续投入。",
        last_reply="华东营收同比增长 12%",
    )
    result = review_card(card.id, board_store=boards)
    assert result is not None and result["passed"] is True
    assert result["score"] >= 80
    assert boards.get_card(card.id).review_status == "passed"

    bad = boards.add_card(board.id, "空报告")
    boards.update_card(bad.id, column="review")
    result = review_card(bad.id, board_store=boards)
    assert result is not None and result["passed"] is False
    fresh = boards.get_card(bad.id)
    assert fresh.column == "doing"
    assert fresh.needs_you is True
    assert fresh.review_status == "failed"
    assert fresh.ask and fresh.ask.get("questions")


def test_board_auto_review_and_formation(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    import app.core.agents.data_analyst.graph as graph
    import app.core.reviewer.reviewer as reviewer_mod

    boards = BoardStore(path=tmp_path / "auto_review_boards.json")
    reviews = ReviewStore(path=tmp_path / "auto_review_reviews.json")
    monkeypatch.setattr(reviewer_mod, "get_service", lambda: reviews)
    monkeypatch.setattr(
        graph,
        "run_analysis",
        lambda session_id, query: SimpleNamespace(
            status="FINISH",
            report="结论：华东营收同比增长 12%，数据来源：orders 表，SQL SELECT region, SUM(amount)。建议继续投入。",
            metadata={},
            error="",
        ),
    )
    board = boards.create_board("自动审查", parallel=3, formation="relay", review_mode="final")
    assert boards._effective_parallel(board) == 1
    card = boards.add_card(board.id, "各区域营收")
    boards.run_card(card.id, wait=True)
    fresh = boards.get_card(card.id)
    assert fresh.column == "review"
    assert fresh.review_status == "passed"
    assert fresh.review_score >= 80
    assert reviews.latest(card.id) is not None


def test_reviewer_api(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.reviews as reviews_route
    import app.main as main

    svc = ReviewStore(path=tmp_path / "api_reviews.json")
    monkeypatch.setattr(reviews_route, "get_service", lambda: svc)
    monkeypatch.setattr(
        reviews_route,
        "review_card",
        lambda card_id, enforce=True: {
            "id": "rvw_1",
            "card_id": card_id,
            "passed": True,
            "score": 100,
            "checks": [],
            "questions": [],
            "summary": "审查通过",
            "created_at": 1,
        },
    )
    with TestClient(main.app) as c:
        r = c.post("/api/v1/reviews/cards/c_1", json={"enforce": True})
        assert r.status_code == 200, r.text
        assert r.json()["review"]["passed"] is True
        assert c.get("/api/v1/reviews/cards/c_1").status_code == 404


# --------------------------------------------------------------------------- #
# Rearview
# --------------------------------------------------------------------------- #
def test_rearview_closed_vocabulary_and_public_export(tmp_path: Path):
    store = RearviewStore(path=tmp_path / "fp.jsonl", freeze_dir=tmp_path / "freezes")
    fp = store.record(chain=["turn", "task", "provider"], mark="✓", kind="board", thread_id="sess-1")
    assert fp is not None
    assert store.record(chain=["turn", "unknown"], mark="✓") is None
    assert store.record(chain=["turn"], mark="x") is None

    rows = store.list()
    assert len(rows) == 1
    assert rows[0].thread_id == "sess-1"
    public = store.export_public()
    assert public == [{"id": fp.id, "at": fp.at, "chain": ["turn", "task", "provider"], "mark": "✓"}]
    assert "thread_id" not in public[0]

    stats = store.stats()
    assert stats["total"] == 1
    assert stats["by_mark"]["✓"] == 1
    frozen = store.freeze()
    assert frozen["count"] == 1
    assert "thread_id" not in frozen["content"]


def test_rearview_api(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.rearview as rearview_route
    import app.main as main

    svc = RearviewStore(path=tmp_path / "api_fp.jsonl", freeze_dir=tmp_path / "api_freezes")
    monkeypatch.setattr(rearview_route, "get_service", lambda: svc)
    with TestClient(main.app) as c:
        r = c.post("/api/v1/rearview/record", json={"chain": ["turn", "task"], "mark": "?", "kind": "turn"})
        assert r.status_code == 201, r.text
        assert c.get("/api/v1/rearview/stats").json()["total"] == 1
        assert c.get("/api/v1/rearview/export").json()["count"] == 1
        assert c.post("/api/v1/rearview/freeze").json()["count"] == 1


# --------------------------------------------------------------------------- #
# Swarm
# --------------------------------------------------------------------------- #
def test_swarm_mentions_done_and_stall(tmp_path: Path):
    store = SwarmStore(path=tmp_path / "swarms.json")
    swarm = store.create_swarm("专题", "分析双十一复盘")
    assert swarm.channels[0].name == "main"
    member = store.add_member(swarm.id, "alpha", role="worker")
    assert member is not None
    channel = store.create_channel(swarm.id, "traffic", "流量分析")
    assert channel is not None

    post = store.post(swarm.id, "coordinator", "@alpha 请分析流量渠道 #traffic", channel="main")
    assert post is not None
    assert "alpha" in post.to
    assert "#traffic" in post.refs
    assert next(m for m in store.get_swarm(swarm.id).members if m.name == "alpha").status == "working"

    done = store.post(swarm.id, "alpha", "流量分析完成 [done]", channel="traffic")
    assert done.kind == "done"
    fresh = store.get_swarm(swarm.id)
    assert next(m for m in fresh.members if m.name == "alpha").done is True

    last = max(p.time for p in fresh.posts)
    stall = store.stall_check(swarm.id, now_ts=last + 200, idle_seconds=180)
    assert stall is not None and stall.kind == "stall"
    assert stall.to == ["coordinator"]
    assert store.stall_check(swarm.id, now_ts=last + 201, idle_seconds=180) is None


def test_swarm_api(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.swarms as swarms_route
    import app.main as main

    svc = SwarmStore(path=tmp_path / "api_swarms.json")
    monkeypatch.setattr(swarms_route, "get_service", lambda: svc)
    with TestClient(main.app) as c:
        r = c.post("/api/v1/swarms", json={"title": "专题", "task": "复盘"})
        assert r.status_code == 201, r.text
        sid = r.json()["swarm"]["id"]
        assert c.post(f"/api/v1/swarms/{sid}/members", json={"name": "alpha"}).status_code == 201
        assert c.post(f"/api/v1/swarms/{sid}/posts", json={"agent": "alpha", "text": "hi @you"}).status_code == 201
        assert len(c.get(f"/api/v1/swarms/{sid}/posts").json()["posts"]) == 2


# --------------------------------------------------------------------------- #
# Plugins
# --------------------------------------------------------------------------- #
def test_plugin_registry_install_enable_invoke(tmp_path: Path):
    store = PluginStore(path=tmp_path / "plugins.json")
    builtins = store.list_plugins()
    assert any(p.id == "diagnostic-skill" for p in builtins)

    installed = store.install_plugin(
        {
            "id": "retail-pack",
            "name": "零售口径包",
            "version": "0.1.0",
            "type": "semantic",
            "entry": "builtin:retail",
            "permissions": ["semantic:read"],
        }
    )
    assert installed.enabled is False
    with pytest.raises(ValueError):
        store.invoke("retail-pack", {})

    enabled = store.set_enabled("retail-pack", True)
    assert enabled is not None and enabled.enabled is True
    result = store.invoke("diagnostic-skill", {"question": "营收下降"})
    assert result["plugin"] == "diagnostic-skill"
    assert len(result["result"]["steps"]) == 3
    assert store.uninstall_plugin("retail-pack") is True
    assert store.uninstall_plugin("diagnostic-skill") is False


def test_plugins_api(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.plugins as plugins_route
    import app.main as main

    svc = PluginStore(path=tmp_path / "api_plugins.json")
    monkeypatch.setattr(plugins_route, "get_service", lambda: svc)
    with TestClient(main.app) as c:
        assert len(c.get("/api/v1/plugins").json()["plugins"]) >= 5
        r = c.post(
            "/api/v1/plugins",
            json={"id": "my-pack", "name": "我的包", "type": "skill", "entry": "builtin:my"},
        )
        assert r.status_code == 201, r.text
        assert c.patch("/api/v1/plugins/my-pack", json={"enabled": True}).status_code == 200
        assert c.post("/api/v1/plugins/diagnostic-skill/invoke", json={"payload": {}}).status_code == 200
        assert c.delete("/api/v1/plugins/my-pack").status_code == 200


# --------------------------------------------------------------------------- #
# Team workspace
# --------------------------------------------------------------------------- #
def test_team_workspace_members_and_submission_protocol(tmp_path: Path):
    store = TeamStore(path=tmp_path / "team.json")
    ws = store.create_workspace("经营分析团队", owner="alice")
    assert ws.members[0].role == "owner"
    bob = store.add_member(ws.id, "bob", role="editor")
    assert bob is not None

    sub = store.submit(ws.id, "bob", "analysis", "华东营收复盘", "结论：同比增长 12%")
    assert sub is not None and sub.status == "pending"
    reviewed = store.review_submission(ws.id, sub.id, "alice", "accepted", "证据充分")
    assert reviewed is not None and reviewed.status == "accepted"
    assert reviewed.reviewer == "alice"

    with pytest.raises(ValueError):
        store.remove_member(ws.id, ws.members[0].id)
    assert store.remove_member(ws.id, bob.id) is True


def test_team_api(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.team as team_route
    import app.main as main

    svc = TeamStore(path=tmp_path / "api_team.json")
    monkeypatch.setattr(team_route, "get_service", lambda: svc)
    with TestClient(main.app) as c:
        r = c.post("/api/v1/team/workspaces", json={"name": "团队", "owner": "alice"})
        assert r.status_code == 201, r.text
        wid = r.json()["workspace"]["id"]
        assert c.post(f"/api/v1/team/workspaces/{wid}/members", json={"name": "bob"}).status_code == 201
        r = c.post(
            f"/api/v1/team/workspaces/{wid}/submissions",
            json={"author": "bob", "kind": "analysis", "title": "复盘", "content": "结论"},
        )
        assert r.status_code == 201, r.text
        sid = r.json()["submission"]["id"]
        r = c.patch(
            f"/api/v1/team/workspaces/{wid}/submissions/{sid}",
            json={"reviewer": "alice", "decision": "accepted", "note": "ok"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["submission"]["status"] == "accepted"
