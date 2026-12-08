"""CONTEXT-BUDGET/01：planner / context 阶段的**总**上下文预算协调。

为什么需要这组测试（真实回归）
--------------------------------
每个能力来源**各自**有预算（渐进式披露 6000、技能正文 8000、MCP 描述**无上限**），
但**没人对总量负责**。接入本地预制的 MCP server（3 个 sqlite-explorer 工具，
``describe_table`` 描述 434 字符）之后：

* planner 的 ``task_context`` = 6261 字符 → 突破
  ``tests/test_plan_sql_contract.py`` 钉的 ``< 6000`` 契约；
* context 阶段 = 6867 字符 → 同理。

本文件钉住"总量协调器"的全部行为契约，特别是三条**不可让步**的红线：
① 结构事实永不裁剪；② 工具的 ``name`` / ``input_schema`` 永不裁剪；
③ 裁剪必须显式点名（不许静默）。
"""
from __future__ import annotations

import json

from app.core.agents.data_analyst.context_budget import (
    MCP_DESC_PER_TOOL_CHARS,
    apply_to_state,
    fit_task_context,
)
from app.core.prompts.budget import enforce_context_budget


def _json_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, default=str))


def _mcp_tool(name: str, desc_len: int = 434) -> dict:
    """模拟一个"描述超长"的第三方 MCP 工具（长度不受我们控制）。"""
    return {
        "name": name,
        "description": "D" * desc_len,
        "input_schema": {
            "type": "object",
            "properties": {
                "table": {"type": "string", "description": "目标表名"},
                "limit": {"type": "integer", "description": "返回行数上限"},
            },
            "required": ["table"],
        },
    }


def _capability_block(n: int) -> str:
    """模拟渐进式披露块：多个 ``### `` 小节，每节一条能力。"""
    parts = []
    for i in range(n):
        parts.append(
            f"### 能力{i}: 指标模板 revenue_rollup\n"
            f"口径定义：{'说明' * 40}\n"
            f"适用场景：{'场景' * 40}"
        )
    return "\n\n".join(parts)


def _skill_block(n: int = 6) -> str:
    parts = []
    for i in range(n):
        parts.append(
            f"### skill-{i}: 归因分析\n"
            f"步骤：{'诊断步骤' * 50}"
        )
    return "\n\n".join(parts)


def _planner_like_ctx() -> dict:
    """planner 形状的 task_context（摊平 ContextModel + 附加字段）。"""
    return {
        "objective": "对比各区域营收表现，识别增长最快的地区",
        "analysis_object": "region",
        "metrics": ["营收"],
        "dimensions": ["region"],
        "discovered_schema": {
            "tables": [{"table": "fact_sales", "row_count": 3120, "columns": [
                {"name": "revenue", "type": "REAL"},
                {"name": "region_id", "type": "TEXT"},
            ]}],
        },
        "sql_dialect": "sqlite",
        "semantic_constraints": "营收口径：fact_sales.revenue 扣除退款",
        "business_semantics": "区域 = dim_region.region_name",
        "available_tools": [
            {"name": "sql_query", "description": "执行 SQL", "input_schema": {"type": "object"}},
            {"name": "schema_search", "description": "搜索表", "input_schema": {"type": "object"}},
        ],
        "external_tools": [_mcp_tool("describe_table"), _mcp_tool("list_tables", 300)],
        "disclosed_capabilities": _capability_block(5),
        "active_skills": _skill_block(6),
        "long_term_memory": "### 长期记忆\n" + ("偏好使用季度口径 " * 80),
        "known_degradation_risks": "### 降级风险\n" + ("MCP server 可能超时 " * 60),
        "available_tables": ["fact_sales", "dim_region", "dim_channel", "dim_product"],
    }


# --------------------------------------------------------------------------- #
# 一、总量约束
# --------------------------------------------------------------------------- #
def test_over_budget_ctx_is_fitted_into_budget():
    ctx = _planner_like_ctx()
    assert _json_len(ctx) > 5600, "夹具本身必须超预算，否则测不到裁剪"

    fitted, notes = fit_task_context(ctx, budget_chars=5600)

    assert _json_len(fitted) <= 5600, f"仍超预算：{_json_len(fitted)}"
    assert notes, "裁剪必须留下说明（不许静默）"


def test_under_budget_ctx_is_untouched():
    ctx = {"objective": "短问题", "discovered_schema": {"tables": []}}
    fitted, notes = fit_task_context(ctx, budget_chars=5600)

    assert fitted == ctx
    assert notes == []


def test_zero_budget_disables_enforcement():
    ctx = _planner_like_ctx()
    fitted, notes = fit_task_context(ctx, budget_chars=0)

    assert fitted == ctx
    assert notes == []


def test_fit_does_not_mutate_input():
    ctx = _planner_like_ctx()
    before = json.dumps(ctx, ensure_ascii=False, sort_keys=True)

    fit_task_context(ctx, budget_chars=2000)

    assert json.dumps(ctx, ensure_ascii=False, sort_keys=True) == before


# --------------------------------------------------------------------------- #
# 二、结构事实永不裁剪（红线）
# --------------------------------------------------------------------------- #
def test_structural_facts_never_trimmed():
    ctx = _planner_like_ctx()

    fitted, _notes = fit_task_context(ctx, budget_chars=3200)

    for key in ("objective", "discovered_schema", "sql_dialect",
                "semantic_constraints", "business_semantics", "available_tools"):
        assert key in fitted, f"{key} 被裁掉了（结构事实不可裁）"
        assert fitted[key] == ctx[key], f"{key} 内容被改动了"


def test_external_tool_contracts_survive_trimming():
    ctx = _planner_like_ctx()

    fitted, _notes = fit_task_context(ctx, budget_chars=2600)

    tools = fitted.get("external_tools")
    assert tools, "external_tools 整块被丢掉"
    assert [t["name"] for t in tools] == ["describe_table", "list_tables"]
    for orig, new in zip(ctx["external_tools"], tools):
        assert new["input_schema"] == orig["input_schema"], "参数契约被裁剪"


def test_mcp_descriptions_are_bounded():
    ctx = _planner_like_ctx()

    fitted, _notes = fit_task_context(ctx, budget_chars=5600)

    for t in fitted.get("external_tools", []):
        desc = t.get("description") or ""
        assert len(desc) <= MCP_DESC_PER_TOOL_CHARS + 40, (
            f"描述未被压到上限内：{len(desc)}"
        )


# --------------------------------------------------------------------------- #
# 三、显式意图（技能正文）优先于自动命中（披露块）
# --------------------------------------------------------------------------- #
def test_skill_body_survives_when_others_are_trimmed():
    ctx = _planner_like_ctx()

    fitted, _notes = fit_task_context(ctx, budget_chars=3400)

    assert "归因分析" in fitted.get("active_skills", ""), (
        "用户显式勾选的技能正文被优先牺牲了"
    )


def test_trimmed_capability_block_names_what_was_dropped():
    ctx = _planner_like_ctx()

    fitted, notes = fit_task_context(ctx, budget_chars=3000)

    blob = fitted.get("disclosed_capabilities", "") + fitted.get("active_skills", "")
    assert "未展开" in blob or "已按上下文预算截断" in blob, (
        "裁剪没有点名丢弃了什么（不许静默）"
    )
    assert notes


def test_notes_report_before_and_after():
    ctx = _planner_like_ctx()

    _fitted, notes = fit_task_context(ctx, budget_chars=5600)

    assert any("上下文预算" in n for n in notes)
    assert any(str(_json_len(ctx)) in n for n in notes), "说明里应含裁剪前字符数"


# --------------------------------------------------------------------------- #
# 四、与 prompt 兜底预算的联动（planner 形状不能被清空）
# --------------------------------------------------------------------------- #
def test_token_budget_fallback_does_not_wipe_planner_context():
    """token 兜底压到极限时，planner 形状的 payload **不能**被清空。

    历史缺陷：``enforce_context_budget`` 的兜底分支写死只保留
    ``("context", "plan")`` 两个键，而 planner / context 阶段的 task_context
    **根本没有这两个键** → 超预算时整个 task_context 被清空，
    连 ``objective`` / ``discovered_schema`` 一起丢，planner 直接瞎编表名。
    """
    ctx = _planner_like_ctx()

    kept, notes = enforce_context_budget(ctx, budget_tokens=1)

    assert kept, "planner 形状的 task_context 被整体清空了"
    assert "objective" in kept
    assert "discovered_schema" in kept
    assert notes


# --------------------------------------------------------------------------- #
# 五、可观测性：裁剪说明必须落到 metadata（降级要可见）
# --------------------------------------------------------------------------- #
def test_context_budget_metadata_is_written():
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id="cb-1", user_query="q")
    apply_to_state(st, ["上下文预算：100 → 90 字符"], "planner")

    assert st.metadata["context_budget"]["stage"] == "planner"
    assert st.metadata["context_budget"]["notes"] == ["上下文预算：100 → 90 字符"]


def test_apply_to_state_ignores_empty_notes():
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id="cb-2", user_query="q")
    apply_to_state(st, [], "planner")

    assert "context_budget" not in st.metadata


# --------------------------------------------------------------------------- #
# 六、节点级集成：planner 必须把裁剪说明落进 metadata
# --------------------------------------------------------------------------- #
def test_planner_writes_context_budget_metadata(monkeypatch):
    """planner 节点跑完后，超预算的裁剪说明必须落进 ``state.metadata``。"""
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.state import (
        AgentState,
        PlanModel,
        PlanStep,
    )

    captured: dict = {}

    def _fake_llm(model_cls, stage, user, **kw):
        captured["user"] = user
        return PlanModel(goal="g", steps=[PlanStep(
            id="step_1", objective="o", action="a", tool="schema_search")]), None

    monkeypatch.setattr(nodes, "_llm_model", _fake_llm)

    class _Spec:
        def __init__(self, name, desc):
            self.name = name
            self.description = desc
            self.input_schema = {"type": "object",
                                 "properties": {"table": {"type": "string"}}}

    # 三个"描述超长"的外部 MCP 工具（复现真实回归的触发条件）
    specs = {
        "describe_table": _Spec("describe_table", "D" * 434),
        "list_tables": _Spec("list_tables", "L" * 380),
        "query_rows": _Spec("query_rows", "Q" * 300),
    }
    monkeypatch.setattr(
        "app.core.integrations.mcp_client.registry.discover_mcp_specs",
        lambda: specs)
    monkeypatch.setattr(nodes, "discover_mcp_specs", lambda: specs, raising=False)

    st = AgentState(session_id="cb-plan", user_query="对比各区域营收")
    nodes.run_planner(st)

    budget_meta = st.metadata.get("context_budget")
    assert budget_meta, "planner 超预算却没有任何裁剪说明（静默降级）"
    assert budget_meta["stage"] == "planner"
    assert budget_meta["notes"]
