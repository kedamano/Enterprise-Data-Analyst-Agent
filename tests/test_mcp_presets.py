"""预置 MCP / Skills 的契约测试（不联网、不启动外部 server）。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.core.integrations.mcp_client.client import _tool_views
from app.core.integrations.mcp_client.store import MCPServerStore, normalize_server
from app.core.skills.store import SkillStore

ROOT = Path(__file__).resolve().parent.parent


def test_mcp_presets_are_valid_and_readonly():
    store = MCPServerStore(ROOT / "data" / "mcp_servers.json")
    servers = store.list()
    ids = {s["id"] for s in servers}
    assert {"dbhub-sqlite", "duckdb-motherduck", "excel-mcp-readonly",
            "fetch", "chart-antv"} <= ids
    for server in servers:
        normalized = normalize_server(server)
        assert normalized["read_only"] is True, server["id"]
        if normalized["enabled"]:
            assert normalized["read_only"] is True, server["id"]


def test_dbhub_preset_is_readonly_config():
    cfg = (ROOT / "config" / "mcp" / "dbhub.toml").read_text(encoding="utf-8")
    assert "readonly = true" in cfg
    assert "execute_sql" in cfg
    assert "search_objects" in cfg


def test_preset_sample_files_exist():
    assert (ROOT / "data" / "sample_analytics.duckdb").is_file()
    assert (ROOT / "data" / "sample_sales.xlsx").is_file()


def test_seeded_skills_are_present_and_imported():
    store = SkillStore(ROOT / "data" / "skills")
    items = {it["id"]: it for it in store.list(include_body=False)}
    expected = {"xlsx", "pdf", "docx", "pptx", "data-science",
                "database-expert", "data-engineering", "statistics-verifier"}
    assert expected <= set(items)
    for sid in expected:
        assert items[sid]["enabled"] is True, sid
        assert items[sid]["origin"], sid
        assert items[sid]["chars"] > 0, sid
        assert (ROOT / "data" / "skills" / sid / "SKILL.md").is_file(), sid


def test_tool_views_reads_mcp_2x_input_schema():
    tool = SimpleNamespace(
        name="execute_sql",
        description="run sql",
        input_schema={"type": "object", "properties": {"sql": {"type": "string"}}},
    )
    views = _tool_views([tool])
    assert views == [{
        "name": "execute_sql",
        "description": "run sql",
        "input_schema": {"type": "object",
                         "properties": {"sql": {"type": "string"}}},
    }]
    legacy = _tool_views([{"name": "x", "description": "d",
                           "inputSchema": {"type": "object"}}])
    assert legacy[0]["input_schema"] == {"type": "object"}
