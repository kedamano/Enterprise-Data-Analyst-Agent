"""SEMANTIC/03 API CRUD + resolve 端点 — 与 caliber API 同构。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.agents.data_analyst.semantic_registry import (
    SemanticMetric,
    SemanticRegistry,
)


def _body(metric: str = "region_revenue", **kw) -> dict:
    base = {
        "metric": metric,
        "display_name": "区域营收",
        "description": "按区域汇总销售收入",
        "sql_template": "SELECT {{维度}} AS dim, ROUND(SUM(revenue),2) AS revenue FROM fact_sales GROUP BY {{维度}} ORDER BY revenue DESC LIMIT {{限额}}",
        "parameters": [
            {"name": "维度", "type": "string", "required": True,
             "default": "", "allow_from": "dim_region.region_id"},
            {"name": "限额", "type": "integer", "required": False,
             "default": "20", "allow_from": ""},
        ],
        "allowed_dimensions": ["region_id"],
        "synonyms": ["GMV", "总营收", "各区域营收"],
        "join_keys": [{"from_table": "fact_sales", "from_col": "region_id",
                       "to_table": "dim_region", "to_col": "region_id"}],
        "grain": "region",
        "unit": "元",
        "period_type": "累计",
    }
    base.update(kw)
    return base


@pytest.fixture()
def _api_registry(monkeypatch, tmp_path: Path) -> SemanticRegistry:
    from app.core.agents.data_analyst import semantic_registry as mod

    reg = SemanticRegistry(path=tmp_path / "semantic_registry.json")
    monkeypatch.setattr(mod, "_default_registry", lambda: reg)
    return reg


def test_api_register_get_list_delete(_api_registry):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        assert c.get("/api/v1/chat/analyze/semantic").json() == []
        r = c.post("/api/v1/chat/analyze/semantic", json=_body())
        assert r.status_code == 201

        r = c.get("/api/v1/chat/analyze/semantic?metric=region_revenue")
        assert r.status_code == 200
        assert r.json()["metric"] == "region_revenue"
        assert r.json()["display_name"] == "区域营收"
        assert r.json()["parameters"][0]["name"] == "维度"

        assert c.get("/api/v1/chat/analyze/semantic?metric=missing").status_code == 404

        c.post("/api/v1/chat/analyze/semantic",
               json=_body(display_name="区域销售收入"))
        got = c.get("/api/v1/chat/analyze/semantic?metric=region_revenue").json()
        assert got["display_name"] == "区域销售收入"

        assert c.delete("/api/v1/chat/analyze/semantic?metric=region_revenue").status_code == 200
        assert c.get("/api/v1/chat/analyze/semantic?metric=region_revenue").status_code == 404


def test_api_rejects_empty_metric(_api_registry):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.post("/api/v1/chat/analyze/semantic", json=_body(metric=""))
        assert r.status_code == 422


def test_api_resolve_exact_and_clarify(_api_registry):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        c.post("/api/v1/chat/analyze/semantic", json=_body())

        r = c.get("/api/v1/chat/analyze/semantic/resolve", params={"query": "各区域营收"})
        assert r.status_code == 200
        data = r.json()
        assert data["needs_clarification"] is False
        assert data["matched"][0]["metric"]["metric"] == "region_revenue"

        r = c.get("/api/v1/chat/analyze/semantic/resolve", params={"query": "活跃用户数"})
        assert r.status_code == 200
        data = r.json()
        assert data["needs_clarification"] is True
        assert data["matched"] == []
