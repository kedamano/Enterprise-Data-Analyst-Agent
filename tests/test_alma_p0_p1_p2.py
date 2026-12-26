"""P0/P1/P2 Alma completion tests: SQLite, RBAC, adapters, scheduler, eval, sandbox, reports, OTel, collaboration."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from app.core.alma.observability import reset as reset_obs
from app.core.alma.observability import snapshot as obs_snapshot
from app.core.alma.observability import span
from app.core.alma.sqlite_store import SqliteJsonStore
from app.core.boards.analysis_board import BoardStore
from app.core.insights.engine import InsightStore
from app.core.insights.notifications import NotificationStore
from app.core.insights.scheduler import InsightScheduler
from app.core.plugins.plugin_system import PluginManifest, PluginStore, sign_manifest
from app.core.quality.loop import QualityStore
from app.core.reports.delivery import ReportDeliveryStore, export_csv, export_html, export_pptx
from app.core.security.auth import Principal
from app.core.semantic_governance.governance import SemanticGovernanceStore
from app.core.team.workspace import TeamStore
from app.core.tools.adapters import execute_query, list_tables


def test_sqlite_store_migrates_legacy_json(tmp_path: Path):
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"version": 1, "items": [{"id": "a"}]}), encoding="utf-8")
    db = SqliteJsonStore(path, namespace="legacy")
    assert db.load({})["items"][0]["id"] == "a"
    assert path.read_bytes()[:16] == b"SQLite format 3\x00"
    assert (tmp_path / "legacy.json.bak").exists()
    db.save({"version": 1, "items": [{"id": "b"}]})
    assert SqliteJsonStore(path, namespace="legacy").load({})["items"][0]["id"] == "b"


def test_board_store_uses_sqlite_and_tenant_scope(tmp_path: Path):
    store = BoardStore(path=tmp_path / "boards.db")
    a = store.create_board("A", tenant="acme")
    b = store.create_board("B", tenant="other")
    assert store.path.read_bytes()[:16] == b"SQLite format 3\x00"
    assert [x.id for x in store.list_boards(tenant="acme")] == [a.id]
    assert store.get_board(b.id, tenant="acme") is None


def test_rbac_api_roles_tenant_and_audit(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.boards as boards_route
    import app.core.security.auth as auth_mod
    import app.main as main
    from app.config import get_settings

    keys = [
        {"key": "k-viewer", "user_id": "v", "tenant": "acme", "roles": ["viewer"]},
        {"key": "k-editor", "user_id": "e", "tenant": "acme", "roles": ["editor"]},
        {"key": "k-other", "user_id": "o", "tenant": "other", "roles": ["editor"]},
    ]
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("AUTH_KEYS", json.dumps(keys))
    monkeypatch.setattr(auth_mod, "AUTH_AUDIT_LOG", tmp_path / "auth.jsonl")
    get_settings.cache_clear()
    auth_mod.reset_quota()
    store = BoardStore(path=tmp_path / "boards.db")
    monkeypatch.setattr(boards_route, "get_service", lambda: store)
    try:
        with TestClient(main.app) as c:
            assert c.get("/api/v1/boards", headers={"X-API-Key": "k-viewer"}).status_code == 200
            r = c.post("/api/v1/boards", json={"name": "viewer-board"}, headers={"X-API-Key": "k-viewer"})
            assert r.status_code == 403
            r = c.post("/api/v1/boards", json={"name": "acme-board"}, headers={"X-API-Key": "k-editor"})
            assert r.status_code == 201
            board_id = r.json()["board"]["id"]
            assert c.get("/api/v1/boards", headers={"X-API-Key": "k-other"}).json()["boards"] == []
            assert c.get(f"/api/v1/boards/{board_id}", headers={"X-API-Key": "k-other"}).status_code == 404
            assert c.get(f"/api/v1/boards/{board_id}", headers={"X-API-Key": "k-editor"}).status_code == 200
        audit_text = (tmp_path / "auth.jsonl").read_text(encoding="utf-8")
        assert "DENY" in audit_text and "boards.create" in audit_text
    finally:
        get_settings.cache_clear()
        auth_mod.reset_quota()


def test_datasource_adapters_excel_and_duckdb(tmp_path: Path):
    from openpyxl import Workbook

    xlsx = tmp_path / "orders.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "orders"
    ws.append(["region", "amount"])
    ws.append(["east", 10])
    ws.append(["west", 20])
    wb.save(xlsx)
    url = f"excel:///{xlsx.as_posix()}"
    tables = list_tables(url, "excel")
    assert tables and tables[0]["table"] == "orders"
    result = execute_query(url, "excel", "SELECT region, SUM(amount) AS total FROM orders GROUP BY region ORDER BY region")
    assert result and result["ok"] and result["rows"][0]["total"] == 10

    duckdb = pytest.importorskip("duckdb")
    db_path = tmp_path / "orders.duckdb"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE orders(region VARCHAR, amount DOUBLE)")
    con.execute("INSERT INTO orders VALUES ('east', 10), ('west', 20)")
    con.close()
    durl = f"duckdb:///{db_path.as_posix()}"
    assert list_tables(durl, "duckdb")[0]["table"] == "orders"
    dres = execute_query(durl, "duckdb", "SELECT region, SUM(amount) AS total FROM orders GROUP BY region ORDER BY region")
    assert dres and dres["ok"] and dres["rows"][1]["total"] == 20.0


def test_insights_scheduler_and_notifications(tmp_path: Path, monkeypatch):
    store = InsightStore(path=tmp_path / "insights.db")
    notifications = NotificationStore(path=tmp_path / "notifications.db")
    store.add_rule({"name": "营收异动", "metric": "revenue", "condition": "change_pct_gt", "threshold": 10}, tenant="acme")
    sched = InsightScheduler(
        store=store,
        notifications=notifications,
        provider=lambda: {"revenue": [100, 150]},
        channels=["in_app", "webhook"],
        webhook_url="https://example.invalid/hook",
        tenant="acme",
    )

    class _Resp:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _Resp())
    result = sched.run_once()
    assert result["created"] == 1
    assert len(result["notifications"]) == 2
    assert notifications.list(tenant="acme")[0].status == "sent"
    assert sched.status()["runs"] == 1
    sched.start(interval_s=1)
    assert sched.status()["running"] is True
    sched.stop()
    assert sched.status()["running"] is False


def test_quality_eval_regression_uses_runner(tmp_path: Path, monkeypatch):
    import app.eval.runner as runner

    monkeypatch.setattr(
        runner,
        "evaluate",
        lambda mode="mock", ids=None: {
            "cases": 5,
            "metrics": {"pass_rate": 1.0},
            "gates": {"quality": {"passed": True}},
        },
    )
    store = QualityStore(path=tmp_path / "quality.db")
    result = store.run_eval_regression(mode="mock", threshold=0.8)
    assert result["passed"] is True
    assert result["cases"] == 5
    exported = store.export_eval_set(tmp_path / "eval_set.jsonl")
    assert exported["count"] == 0


def test_semantic_governance_validate_history_rollback_impact(tmp_path: Path):
    store = SemanticGovernanceStore(path=tmp_path / "gov.db")
    store.upsert(
        {
            "metric": "region_revenue",
            "display_name": "区域营收",
            "sql_template": "SELECT region, SUM(amount) FROM orders GROUP BY region",
            "lineage": [{"from": "orders.amount", "to": "region_revenue"}],
        },
        actor="alice",
    )
    assert store.validate("region_revenue")["ok"] is True
    store.upsert(
        {
            "metric": "region_revenue",
            "display_name": "区域营收",
            "sql_template": "DELETE FROM orders",
            "lineage": [{"from": "orders.amount", "to": "region_revenue"}],
        },
        actor="bob",
    )
    assert store.validate("region_revenue")["ok"] is False
    history = store.history("region_revenue")
    assert history and history[0]["version"] == "1.0"
    restored = store.rollback("region_revenue", "1.0", actor="carol")
    assert restored is not None and "SELECT" in restored.sql_template
    store.upsert(
        {
            "metric": "gmv",
            "display_name": "GMV",
            "sql_template": "SELECT SUM(amount) FROM orders",
            "lineage": [{"from": "region_revenue", "to": "gmv"}],
        }
    )
    impact = store.impact("region_revenue")
    assert "gmv" in impact["downstream"]


def test_plugin_sandbox_benign_and_blocked(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PLUGIN_SIGNING_SECRET", "sandbox-secret")
    plugin_dir = tmp_path / "sandbox-plugin"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.py").write_text(
        "def run(payload):\n    return {'echo': payload.get('x', 0) * 2}\n",
        encoding="utf-8",
    )
    store = PluginStore(path=tmp_path / "plugins.db")
    manifest = PluginManifest(
        id="sandbox-pack",
        name="沙箱插件",
        type="skill",
        entry="file:plugin.py",
        permissions=["analysis:read"],
        path=str(plugin_dir),
    )
    manifest.signature = sign_manifest(manifest, "sandbox-secret")
    store.install_plugin(manifest.model_dump())
    store.set_enabled("sandbox-pack", True)
    result = store.invoke("sandbox-pack", {"x": 21})
    assert result["result"]["ok"] is True
    assert result["result"]["result"]["echo"] == 42
    assert result["result"]["sandbox"] is True

    (plugin_dir / "bad.py").write_text(
        "import socket\ndef run(payload):\n    return {}\n",
        encoding="utf-8",
    )
    bad = PluginManifest(
        id="bad-sandbox",
        name="坏插件",
        type="skill",
        entry="file:bad.py",
        permissions=["analysis:read"],
        path=str(plugin_dir),
    )
    bad.signature = sign_manifest(bad, "sandbox-secret")
    store.install_plugin(bad.model_dump())
    store.set_enabled("bad-sandbox", True)
    bad_result = store.invoke("bad-sandbox", {})
    assert bad_result["result"]["ok"] is False
    assert "blocked" in bad_result["result"]["error"]


def test_report_versions_diff_html_csv_and_multislide_pptx(tmp_path: Path):
    store = ReportDeliveryStore(path=tmp_path / "reports.db")
    v1 = store.save_version("s1", "line one\nline two", author="alice", note="初稿")
    v2 = store.save_version("s1", "line one\nline three", author="bob", note="修订")
    assert [v.version for v in store.list_versions("s1")] == [2, 1]
    diff = store.diff_versions(v1.id, v2.id)
    assert "-line two" in diff["diff"] and "+line three" in diff["diff"]
    html = export_html("<script>x</script>", "标题", ["批注一"])
    assert "&lt;script&gt;" in html and "批注一" in html
    csv_bytes = export_csv([{"rows": [{"a": 1, "b": 2}]}])
    assert csv_bytes.decode("utf-8-sig").startswith("a,b")
    pptx = export_pptx("标题", [f"line {i}" for i in range(30)])
    with zipfile.ZipFile(io.BytesIO(pptx)) as zf:
        slides = [n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
        assert len(slides) == 3
        assert "标题" in zf.read("ppt/slides/slide1.xml").decode("utf-8")


def test_observability_emits_otel_span(monkeypatch):
    reset_obs()
    captured = []
    monkeypatch.setattr(
        "app.infrastructure.observability.otel_trace.emit_span",
        lambda **kwargs: captured.append(kwargs),
    )
    with span("alma.test", tenant="acme"):
        pass
    snap = obs_snapshot()
    assert snap["spans"]["alma.test"]["count"] == 1
    assert captured and captured[0]["stage"] == "alma.test"
    assert captured[0]["status"] == "SUCCESS"


def test_team_collaboration_comments_assign_presence_activity(tmp_path: Path):
    store = TeamStore(path=tmp_path / "team.db")
    ws = store.create_workspace("团队", owner="alice", tenant="acme")
    store.add_member(ws.id, "bob", role="editor", actor="alice")
    sub = store.submit(ws.id, "bob", "analysis", "复盘", "结论")
    comment = store.add_comment(ws.id, sub.id, "alice", "请补充口径")
    assert comment is not None and comment.text == "请补充口径"
    assigned = store.assign_submission(ws.id, sub.id, "bob", actor="alice")
    assert assigned is not None and assigned.assignee == "bob"
    presence = store.heartbeat(ws.id, "bob")
    assert "bob" in presence
    assert any(a.action == "comment.add" for a in store.activity(ws.id))


def test_team_stream_and_new_routes(monkeypatch, tmp_path: Path):
    from fastapi.testclient import TestClient

    import app.api.routes.insights as insights_route
    import app.api.routes.reports as reports_route
    import app.api.routes.team as team_route
    import app.main as main

    team = TeamStore(path=tmp_path / "team.db")
    insights = InsightStore(path=tmp_path / "insights.db")
    notifications = NotificationStore(path=tmp_path / "notifications.db")
    reports = ReportDeliveryStore(path=tmp_path / "reports.db")
    monkeypatch.setattr(team_route, "get_service", lambda: team)
    monkeypatch.setattr(insights_route, "get_service", lambda: insights)
    monkeypatch.setattr(insights_route, "get_notification_service", lambda: notifications)
    monkeypatch.setattr(reports_route, "get_service", lambda: reports)
    ws = team.create_workspace("团队", owner="alice")
    with TestClient(main.app) as c:
        r = c.get(f"/api/v1/team/workspaces/{ws.id}/stream?max_events=1&interval=0.05")
        assert r.status_code == 200 and "text/event-stream" in r.headers["content-type"]
        assert c.post(f"/api/v1/team/workspaces/{ws.id}/heartbeat", json={"member": "alice"}).status_code == 200
        assert c.get(f"/api/v1/team/workspaces/{ws.id}/activity").status_code == 200
        assert c.get("/api/v1/insights/scheduler/status").status_code == 200
        assert c.get("/api/v1/insights/notifications").status_code == 200
        assert c.post("/api/v1/reports/versions", json={"session_id": "s1", "report": "r"}).status_code == 201
        assert c.get("/api/v1/reports/versions?session_id=s1").status_code == 200
        assert c.post("/api/v1/reports/export/html", json={"report": "r", "title": "T"}).status_code == 200
