"""SEMANTIC/02 编排接线：Planner 拿到 semantic_constraints 后产出合法计划；
歧义/参数不足问题必须走 CLARIFY 而不是硬猜。

同时钉住回归纪律：既有完整流水线（华北营收下滑 + 产品维度下钻）不得被
语义层的新澄清打断成 CLARIFY。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.nodes import run_context, run_planner
from app.core.agents.data_analyst.state import AgentState
from app.infrastructure.llm.router import reset_llm
from app.core.memory import short_term

pytestmark = pytest.mark.quarantine

# QUAR/03：全量 ordering 污染（小组合/单跑全绿），下沉到 quarantine job 非阻塞跑。


@pytest.fixture()
def mock_llm_env(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()
    # 让语义层读到真实的种子注册表（与 data/semantic_registry.json 一致）
    from app.core.agents.data_analyst import semantic_registry as sem_mod
    from app.core.agents.data_analyst.semantic_registry import SemanticRegistry

    monkeypatch.setattr(sem_mod, "_default", None)
    monkeypatch.setattr(sem_mod, "_default_registry",
                        lambda: SemanticRegistry(path="data/semantic_registry.json"))
    yield
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def _plan_json(metric_sql: str | None = None) -> str:
    sql = metric_sql or ("SELECT region_id AS dim, ROUND(SUM(revenue),2) AS revenue "
                         "FROM fact_sales GROUP BY region_id ORDER BY revenue DESC LIMIT 20")
    return json.dumps({
        "goal": "按区域汇总营收",
        "steps": [{
            "id": "step_1", "objective": "取区域营收", "action": "执行 SQL 聚合",
            "tool": "sql_query", "dependencies": [], "expected_output": "区域营收汇总",
            "success_criteria": "返回非空聚合结果",
            "input": {"sql": sql},
        }],
        "stopping_criteria": ["拿到区域营收汇总"],
        "risk_points": [],
    })


def _ctx_json(clarify: bool = False) -> str:
    return json.dumps({
        "objective": "分析营收", "metrics": ["营收"], "dimensions": [],
        "clarification_required": clarify,
        "clarification_questions": ["请明确维度"] if clarify else [],
        "assumptions": [],
    })


# --------------------------------------------------------------------------- #
# Planner 注入 semantic_constraints
# --------------------------------------------------------------------------- #
def test_planner_payload_carries_semantic_constraints(mock_llm_env, monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes

    seen: list[str] = []

    def _llm(stage, user, json_mode=True):
        seen.append(user)
        if stage == "planner":
            return _plan_json()
        return _ctx_json()

    monkeypatch.setattr(nodes, "_llm", _llm)
    st = AgentState(session_id="sc_plan", user_query="各区域营收")
    st.context.objective = "各区域营收"
    nodes.run_planner(st)

    assert seen, "planner 必须被调用"
    planner_user = seen[-1]
    assert "semantic_constraints" in planner_user, "planner 必须拿到语义约束"
    assert "region_revenue" in planner_user, "命中指标名应注入"
    assert "sql_template" in planner_user, "模板应注入"
    assert "维度" in planner_user, "参数占位符应注入"
    assert "fact_sales" in planner_user
    assert st.plan.steps, "planner 应产出合法计划"
    assert st.plan.steps[0].input and st.plan.steps[0].input["sql"]


def test_planner_without_hit_has_no_semantic_constraints(mock_llm_env, monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes

    seen: list[str] = []

    def _llm(stage, user, json_mode=True):
        seen.append(user)
        return _plan_json() if stage == "planner" else _ctx_json()

    monkeypatch.setattr(nodes, "_llm", _llm)
    st = AgentState(session_id="sc_none", user_query="帮我看看这个csv")
    st.context.objective = "csv 分析"
    nodes.run_planner(st)
    assert "semantic_constraints" not in seen[-1], "未命中指标不得注入空壳约束"


# --------------------------------------------------------------------------- #
# CLARIFY：命中但参数不足必须反问，不硬猜
# --------------------------------------------------------------------------- #
def test_matched_but_missing_dimension_clarifies(mock_llm_env, monkeypatch):
    """「订单量」命中渠道订单数模板，但没给渠道维度 → 反问维度而不是拿默认硬跑。"""
    import app.core.agents.data_analyst.nodes as nodes

    def _llm(stage, user, json_mode=True):
        return _plan_json() if stage == "planner" else _ctx_json()

    monkeypatch.setattr(nodes, "_llm", _llm)
    st = run_context(AgentState(session_id="sc_dim", user_query="订单量"))

    assert st.status == "CLARIFY", st.status
    assert st.metadata.get("semantic_clarify") is True
    qs = "".join(st.metadata.get("clarification", {}).get("questions") or [])
    assert "维度" in qs


def test_vague_query_does_not_hard_fabricate(mock_llm_env, monkeypatch):
    """「活跃用户数」未注册：不得硬猜成某个已注册指标；未命中时不产出约束、
    不注入模板，澄清交由既有 LLM 回环（避免打断既有全链）。"""
    import app.core.agents.data_analyst.nodes as nodes

    def _llm(stage, user, json_mode=True):
        if stage == "planner":
            return _plan_json()
        return _ctx_json()

    monkeypatch.setattr(nodes, "_llm", _llm)
    st = run_context(AgentState(session_id="sc_vague", user_query="活跃用户数"))

    assert st.metadata.get("semantic_constraint") is None, st.metadata.get("semantic_constraint")
    assert st.status == "UNDERSTAND", st.status


def test_llm_clarify_still_wins_on_followup(mock_llm_env, monkeypatch):
    """既有 Clarify 回环不被语义层叠加打断：LLM 已要求澄清时，走原回环。"""
    import app.core.agents.data_analyst.nodes as nodes

    def _llm(stage, user, json_mode=True):
        if stage == "planner":
            return _plan_json()
        return _ctx_json(clarify=True)

    monkeypatch.setattr(nodes, "_llm", _llm)
    st = run_context(AgentState(session_id="sc_llm", user_query="各区域营收"))
    # 命中且维度充足 → 语义层不澄清，交给 LLM 的澄清逻辑判定
    assert st.status == "CLARIFY"
    assert "请明确维度" in (st.metadata.get("clarification", {}).get("questions") or [])
    assert st.metadata.get("semantic_clarify") is not True, "语义层不应覆盖 LLM 澄清"


# --------------------------------------------------------------------------- #
# 回归：完整流水线（华北营收 + 产品维度下钻）不被语义层打断
# --------------------------------------------------------------------------- #
def test_full_pipeline_still_reaches_planner(mock_llm_env, monkeypatch):
    import app.core.agents.data_analyst.nodes as nodes
    from app.core.agents.data_analyst.graph import run_analysis

    def _llm(stage, user, json_mode=True):
        if stage == "planner":
            return _plan_json()
        if stage == "context":
            return _ctx_json()
        return nodes.get_llm().complete("", user, stage=stage, json_mode=json_mode)

    st = run_analysis("sc_e2e", "分析最近半年华北地区营收下滑的原因，按产品维度下钻")
    assert st.status != "CLARIFY", f"语义层不得打断既有全链：{st.error}"
    assert st.plan.steps, "应产出计划"
