"""HARNESS/01：五项通用 agent harness 能力契约测试。

覆盖：hooks（s04）、工具注册表（s02）、LLM 主动上下文压缩（s08）、
独立 Goal 判官（s17）、真·子 agent（s06）。每项默认关，测试显式开开关。
"""
from __future__ import annotations

import pytest

from app.config import get_settings


# --------------------------------------------------------------------------- #
# HOOK/01（s04）
# --------------------------------------------------------------------------- #
class TestHooks:
    def setup_method(self):
        from app.core.harness import hooks
        hooks.unregister_all()
        get_settings.cache_clear()

    def teardown_method(self):
        from app.core.harness import hooks
        hooks.unregister_all()
        get_settings.cache_clear()

    def test_pre_tool_use_deny_blocks_call(self):
        from app.core.harness import hooks

        def deny_sql(payload):
            if payload["tool"] == "sql_query":
                return hooks.HookOutcome(hooks.HookDecision.DENY, "policy: no raw sql")
            return None

        hooks.register_hook(hooks.HookEvent.PRE_TOOL_USE, deny_sql)
        result, stats = hooks.wrap_tool_call(
            "sql_query", {"sql": "select 1"}, "sess", "s1",
            invoke=lambda: {"ok": True, "rows": [1]})
        assert stats.pre_denied is True
        assert result["hook_denied"] is True
        assert "policy" in result["error"]

    def test_allow_passes_through_and_emits_post(self):
        from app.core.harness import hooks

        seen = []
        hooks.register_hook(hooks.HookEvent.POST_TOOL_USE,
                            lambda p: seen.append(p["tool"]))
        result, stats = hooks.wrap_tool_call(
            "python_analysis", {"code": "1"}, "sess", "s1",
            invoke=lambda: {"ok": True})
        assert stats.pre_denied is False
        assert result == {"ok": True}
        assert seen == ["python_analysis"]

    def test_hook_exception_is_fail_open(self):
        from app.core.harness import hooks

        def bad(_payload):
            raise RuntimeError("boom")

        hooks.register_hook(hooks.HookEvent.PRE_TOOL_USE, bad)
        result, stats = hooks.wrap_tool_call(
            "x", {}, "sess", "s1", invoke=lambda: {"ok": True})
        assert stats.pre_denied is False  # 故障不 deny
        assert result == {"ok": True}

    def test_registration_bounded(self):
        from app.core.harness import hooks
        for i in range(hooks.MAX_HOOKS_PER_EVENT + 10):
            hooks.register_hook(hooks.HookEvent.STOP, lambda p: None)
        assert hooks.registered(hooks.HookEvent.STOP) == hooks.MAX_HOOKS_PER_EVENT

    def test_execute_tool_denies_when_enabled(self, monkeypatch):
        from app.core.harness import hooks
        from app.core.tools import execute_tool

        s = get_settings()
        monkeypatch.setattr(s, "harness_hooks_enabled", True, raising=False)
        hooks.register_hook(
            hooks.HookEvent.PRE_TOOL_USE,
            lambda p: hooks.HookOutcome(hooks.HookDecision.DENY, "blocked"))
        res = execute_tool("s1", "sql_query", {"sql": "select 1"}, "sess")
        assert res.status == "FAILED"
        assert res.error_class == "NON_RETRYABLE"
        assert "hook denied" in (res.error or "")


# --------------------------------------------------------------------------- #
# TOOLREG/01（s02）
# --------------------------------------------------------------------------- #
class TestToolRegistry:
    def teardown_method(self):
        # 清理运行期追加的工具，防污染其他测试
        from app.core.tools import specs as sp
        for name in ("__test_tool__", "__test_tool_np__"):
            sp.TOOL_SPECS.pop(name, None)
        sp.NOT_PLANNABLE_TOOLS = sp.NOT_PLANNABLE_TOOLS - {
            "__test_tool__", "__test_tool_np__"}

    def test_register_tool_writes_spec_and_plannable(self):
        from app.core.harness.tool_registry import register_tool
        from app.core.tools import specs as sp
        from app.core.tools.specs import ToolPermission, ToolSpec

        @register_tool(ToolSpec(
            name="__test_tool__", description="t", permission=ToolPermission.COMPUTE,
            timeout_s=5, data_scope="test", rate_limit_per_min=10))
        def handler(params):
            return {"ok": True}

        assert "__test_tool__" in sp.TOOL_SPECS
        assert "__test_tool__" not in sp.NOT_PLANNABLE_TOOLS

    def test_register_tool_not_plannable_extends_frozenset(self):
        from app.core.harness.tool_registry import register_tool
        from app.core.tools import specs as sp
        from app.core.tools.specs import ToolPermission, ToolSpec

        register_tool(ToolSpec(
            name="__test_tool_np__", description="t",
            permission=ToolPermission.COMPUTE, timeout_s=5, data_scope="test",
            rate_limit_per_min=10), handler=lambda p: {"ok": True}, plannable=False)
        assert "__test_tool_np__" in sp.NOT_PLANNABLE_TOOLS

    def test_duplicate_registration_raises(self):
        from app.core.harness.tool_registry import ToolRegistrationError, register_tool
        from app.core.tools.specs import ToolPermission, ToolSpec
        with pytest.raises(ToolRegistrationError):
            register_tool(ToolSpec(
                name="sql_query", description="dup",
                permission=ToolPermission.READ_DATA, timeout_s=5,
                data_scope="t", rate_limit_per_min=1))

    def test_existing_tools_unaffected(self):
        from app.core.tools.specs import TOOL_SPECS
        # 内置工具仍齐全
        for name in ("sql_query", "python_analysis", "schema_search"):
            assert name in TOOL_SPECS


# --------------------------------------------------------------------------- #
# CTX-ACT/01（s08）
# --------------------------------------------------------------------------- #
class TestActiveCompression:
    def test_disabled_by_default(self):
        from app.core.memory.active_compression import apply_active_compression
        get_settings.cache_clear()
        state = {"tool_results": [], "user_query": "q", "metadata": {}}
        # 用 SimpleNamespace 模拟 state
        from types import SimpleNamespace
        st = SimpleNamespace(tool_results=[], user_query="q", metadata={})
        stats = apply_active_compression(st)
        assert stats["summarized"] == 0

    def test_skips_mock_llm(self):
        from app.core.memory.active_compression import apply_active_compression
        get_settings.cache_clear()
        s = get_settings()
        s.context_active_compression_enabled = True
        s.mock_llm = True  # use_mock_llm 是只读 property，改底层字段
        from types import SimpleNamespace
        st = SimpleNamespace(tool_results=[], user_query="q", metadata={})
        stats = apply_active_compression(st)
        assert stats["skipped_mock"] is True
        get_settings.cache_clear()


# --------------------------------------------------------------------------- #
# GOALJUDGE/01（s17）
# --------------------------------------------------------------------------- #
class TestGoalJudge:
    def test_disabled_returns_none(self):
        from app.core.agents.data_analyst.goal_judge import judge_goal
        get_settings.cache_clear()
        assert judge_goal(_fake_state()) is None

    def test_should_replan_respects_quota(self):
        from app.core.agents.data_analyst.goal_judge import GoalVerdict, should_replan_from_judge
        get_settings.cache_clear()
        s = get_settings()
        s.goal_judge_enabled = True
        s.goal_judge_max_extra_replans = 1
        st = _fake_state()
        v = GoalVerdict(satisfied=False, missing=["缺环比"])
        go, why = should_replan_from_judge(st, v)
        assert go is True
        # 额度用尽后不再追加
        st.metadata["goal_judge_replans"] = 1
        go2, why2 = should_replan_from_judge(st, v)
        assert go2 is False
        get_settings.cache_clear()


def _fake_state():
    from types import SimpleNamespace
    plan = SimpleNamespace(goal="分析营收")
    analysis = SimpleNamespace(findings=[SimpleNamespace(finding="营收增长 10%")])
    return SimpleNamespace(
        plan=plan, user_query="分析营收", analysis=analysis,
        tool_results=[], replan_count=0, metadata={})


# --------------------------------------------------------------------------- #
# SUBAGENT/01（s06）
# --------------------------------------------------------------------------- #
class TestSubagent:
    def test_disabled_returns_not_ok(self):
        from app.core.agents.data_analyst.subagent import run_subagent
        get_settings.cache_clear()
        out = run_subagent("do something", evidence=["x"])
        assert out["ok"] is False
        assert "enabled" in out["error"]

    def test_empty_brief_rejected(self):
        from app.core.agents.data_analyst.subagent import run_subagent
        get_settings.cache_clear()
        s = get_settings()
        s.subagent_delegation_enabled = True
        out = run_subagent("  ")
        assert out["ok"] is False
        assert "empty" in out["error"]
        get_settings.cache_clear()
