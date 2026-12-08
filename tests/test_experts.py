"""EXPERT/01: expert roster + per-stage injection.

Covers: roster integrity, resolve filtering, per-stage render gating, budget
cap, fail-open, payload wiring from state.metadata, and the read-only endpoint.
"""
from __future__ import annotations

from types import SimpleNamespace

from app.core.agents.data_analyst import experts
from app.core.agents.data_analyst.experts import (
    EXPERT_ROSTER,
    list_experts,
    render_expert_guidance,
    resolve_experts,
)


def test_roster_integrity():
    experts_list = list_experts()
    assert experts_list and len(experts_list) == len(EXPERT_ROSTER)
    for e in experts_list:
        assert e["id"] in EXPERT_ROSTER
        assert e["name"] and e["description"]
        assert e["stages"], "every expert must declare at least one stage"


def test_resolve_filters_unknown_and_dedupes():
    out = resolve_experts(["sql_optimizer", "bogus", "sql_optimizer", ""])
    assert out == ["sql_optimizer"]
    assert resolve_experts(None) == []


def test_render_gated_by_stage():
    # viz_expert only participates in reporter -> no guidance in analyst
    assert render_expert_guidance(["viz_expert"], "analyst") == ""
    assert "viz_expert" in render_expert_guidance(["viz_expert"], "reporter")


def test_render_no_selection_returns_empty():
    assert render_expert_guidance(None, "analyst") == ""
    assert render_expert_guidance([], "analyst") == ""


def test_render_budget_cap():
    out = render_expert_guidance(["sql_optimizer"], "executor", max_chars=40)
    assert "超长已截断" in out


def test_render_fail_open(monkeypatch):
    # Force an exception inside rendering -> must return "" not raise.
    monkeypatch.setattr(experts, "resolve_experts",
                        lambda ids: (_ for _ in ()).throw(RuntimeError("boom")))
    assert render_expert_guidance(["sql_optimizer"], "executor") == ""


def _state(eids):
    return SimpleNamespace(metadata={"expert_ids": eids} if eids else {})


def test_node_payload_wiring(monkeypatch):
    from app.core.agents.data_analyst.nodes import _expert_payload
    assert _expert_payload(_state([]), "analyst") == {}
    out = _expert_payload(_state(["statistician"]), "analyst")
    assert "active_experts" in out and "active_expert_ids" in out
    assert out["active_expert_ids"] == ["statistician"]
    # stage gating: statistician not in reporter
    assert _expert_payload(_state(["statistician"]), "reporter") == {}


def test_state_metadata_wiring():
    # _new_state must copy valid expert ids into metadata.
    import app.core.agents.data_analyst.graph as graph
    st = graph._new_state("sess-x", "q", None, False, None, ["sql_optimizer", "nope"])
    assert st.metadata.get("expert_ids") == ["sql_optimizer"]
    st2 = graph._new_state("sess-x", "q", None, False, None, None)
    assert "expert_ids" not in st2.metadata


def test_roster_endpoint():
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        r = client.get("/api/v1/experts")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == len(EXPERT_ROSTER)
    ids = {e["id"] for e in body["experts"]}
    assert "sql_optimizer" in ids and "statistician" in ids
