"""P0 纵向切片：口径可纠正 + 反馈回流 + 可编辑计划。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.agents.data_analyst.caliber_registry import CaliberRegistry
from app.core.agents.data_analyst.semantic_registry import SemanticMetric, SemanticRegistry


def _metric() -> SemanticMetric:
    return SemanticMetric(
        metric="region_revenue",
        display_name="区域营收",
        description="按区域汇总销售收入",
        sql_template="SELECT {{维度}} AS dim, SUM(revenue) AS revenue FROM fact_sales GROUP BY {{维度}}",
        allowed_dimensions=["region_id"],
        synonyms=["各区域营收"],
        owner="数据治理组",
        version="1.2",
    )


@pytest.fixture()
def semantic_env(monkeypatch, tmp_path: Path):
    from app.core.agents.data_analyst import clarify_memory, semantic_registry

    sem = SemanticRegistry(path=tmp_path / "semantic.json")
    sem.register(_metric())
    cal = CaliberRegistry(path=tmp_path / "caliber.json")
    # 用模块级 _default 注入，避免替换函数对象后污染已导入的 route 绑定
    monkeypatch.setattr(semantic_registry, "_default", sem)
    clarify_memory.set_caliber_registry(cal)
    yield sem, cal
    clarify_memory.set_caliber_registry(None)


def test_semantic_correction_is_persisted_and_returned(semantic_env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.post(
            "/api/v1/chat/analyze/semantic/correct",
            json={
                "metric": "region_revenue",
                "correction": "营收不含退款，按自然月统计",
                "question": "各区域营收",
                "session_id": "s1",
            },
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["stored"]["answer"] == "营收不含退款，按自然月统计"

        got = c.get(
            "/api/v1/chat/analyze/semantic/corrections",
            params={"metric": "region_revenue"},
        )
        assert got.status_code == 200
        assert got.json()["correction"]["answer"] == "营收不含退款，按自然月统计"


def test_semantic_resolution_carries_governance_fields(semantic_env):
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id="sem_gov", user_query="各区域营收")
    res = nodes._semantic_resolution(st)
    assert res["metric"] == "region_revenue"
    assert res["owner"] == "数据治理组"
    assert res["version"] == "1.2"
    assert res["updated_at"]
    assert res["matched_terms"]


def test_feedback_correction_and_export(tmp_path: Path, monkeypatch):
    from app.infrastructure.feedback import feedback_store as fs

    db = tmp_path / "feedback.db"
    monkeypatch.setattr(fs, "_db_path", lambda: db)

    fs.submit_feedback(
        session_id="fb-1",
        rating=-1,
        comment="口径不对",
        correction="营收应扣除退款",
        report_snippet="报告片段",
    )
    row = fs.get_feedback("fb-1")
    assert row is not None
    assert row["correction"] == "营收应扣除退款"

    cases = fs.list_feedback_cases()
    assert len(cases) == 1
    assert cases[0]["session_id"] == "fb-1"

    out = tmp_path / "cases.jsonl"
    result = fs.export_feedback_cases(path=out)
    assert result["count"] == 1
    assert out.exists()
    assert "营收应扣除退款" in out.read_text(encoding="utf-8")


def test_plan_override_is_applied_and_skips_planner():
    from app.core.agents.data_analyst.graph import _apply_plan_override
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id="plan_override", user_query="各区域营收")
    st.metadata["plan_override"] = {
        "goal": "按区域汇总营收",
        "steps": [
            {
                "id": "step_1",
                "objective": "取区域营收",
                "action": "执行 SQL 聚合",
                "tool": "sql_query",
                "input": {"sql": "SELECT region_id, SUM(revenue) FROM fact_sales GROUP BY region_id"},
            }
        ],
    }
    assert _apply_plan_override(st) is True
    assert st.plan.steps[0].objective == "取区域营收"
    assert st.metadata["plan_override_pending"] is True
    assert st.metadata["plan_override_applied"] is True


def test_analyze_response_exposes_semantic_assumptions_plan():
    from app.api.routes.chat import _to_response
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id="resp_p0", user_query="各区域营收", status="FINISH")
    st.metadata["semantic_constraint"] = {
        "metric": "region_revenue",
        "display_name": "区域营收",
        "owner": "数据治理组",
        "version": "1.2",
    }
    st.context.assumptions = ["时间范围自动推断为最近可用区间"]
    from app.core.agents.data_analyst.state import PlanStep

    st.plan.steps = [
        PlanStep(
            id="step_1",
            objective="取区域营收",
            action="执行 SQL 聚合",
            tool="sql_query",
        )
    ]
    body = _to_response(st)
    assert body.semantic["metric"] == "region_revenue"
    assert body.assumptions == ["时间范围自动推断为最近可用区间"]
    assert body.plan["steps"][0]["objective"] == "取区域营收"


def test_sse_frame_carries_semantic_assumptions_plan(monkeypatch):
    from fastapi.testclient import TestClient

    import app.api.routes.chat as chat
    import app.main as main
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id="sse_p0", user_query="各区域营收", status="FINISH")
    st.metadata["semantic_constraint"] = {"metric": "region_revenue", "display_name": "区域营收"}
    st.context.assumptions = ["时间范围自动推断"]
    from app.core.agents.data_analyst.state import PlanStep

    st.plan.steps = [
        PlanStep(id="step_1", objective="取区域营收", action="SQL", tool="sql_query")
    ]
    monkeypatch.setattr(chat, "stream_analysis", lambda *a, **kw: iter([st]))

    with TestClient(main.app).stream(
        "POST", "/api/v1/chat/analyze/stream", json={"query": "各区域营收"}
    ) as r:
        text = "".join(r.iter_text())
    assert "region_revenue" in text
    assert "时间范围自动推断" in text
    assert "取区域营收" in text


def test_plan_override_invalid_falls_back():
    from app.core.agents.data_analyst.graph import _apply_plan_override
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id="plan_bad", user_query="q")
    st.metadata["plan_override"] = {"steps": []}
    assert _apply_plan_override(st) is False
    assert st.metadata["plan_override_error"] == "empty_plan"
