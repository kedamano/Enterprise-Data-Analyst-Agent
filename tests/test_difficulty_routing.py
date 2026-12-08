"""ROUTE/02: difficulty-based tier routing tests.

Coverage: (1) switch defaults off; (2) light query on analyst/reporter drops
heavy -> light when enabled + light pool configured; (3) heavy query keeps
heavy; (4) no light pool -> keeps heavy (no pointless downgrade); (5) non-heavy
stages unaffected; (6) failure auto-escalation heavy -> light.
"""
from __future__ import annotations

from unittest.mock import patch

from app.config import Settings
from app.infrastructure.llm.router import BaseLLM


class _StubLLM(BaseLLM):
    def __init__(self, name: str = "stub", fail: bool = False) -> None:
        self.name = name
        self.calls: list[dict] = []
        self.fail = fail

    def _do_complete(self, system, user, stage="", json_mode=False, temperature=None) -> str:
        self.calls.append({"stage": stage})
        if self.fail:
            raise RuntimeError(f"{self.name} unavailable")
        return f"ok-{self.name}"


def _settings(routes, *, diff_on=False, escalate=True) -> Settings:
    return Settings(
        llm_routes=routes,
        llm_api_key="sk-dummy",
        mock_llm=False,
        difficulty_routing_enabled=diff_on,
        difficulty_escalate_on_failure=escalate,
    )


_ROUTES = [
    {"model": "cheap-a", "base_url": "http://a", "api_key": "ka",
     "priority": 0, "weight": 1, "tier": "light"},
    {"model": "heavy-x", "base_url": "http://x", "api_key": "kx",
     "priority": 0, "weight": 1, "tier": "heavy"},
]


def _build(settings):
    """Build a StageLLM whose per-tier routers are stubs keyed by tier."""
    with patch("app.infrastructure.llm.stage_router.RouterLLM") as M:
        stubs = {"light": _StubLLM("light"), "heavy": _StubLLM("heavy")}

        def _from_configs(configs, st):
            models = {c.model for c in configs}
            return stubs["heavy"] if "heavy-x" in models else stubs["light"]

        M.from_configs.side_effect = _from_configs
        from app.infrastructure.llm.stage_router import StageLLM
        return StageLLM(settings), stubs


def test_default_disabled():
    assert Settings(llm_api_key="sk-d", mock_llm=False).difficulty_routing_enabled is False


def test_light_query_downgrades_to_light():
    s = _settings(_ROUTES, diff_on=True)
    stage, stubs = _build(s)
    out = stage._do_complete("sys", "本月总销售额是多少", stage="analyst")
    assert out == "ok-light"
    assert len(stubs["light"].calls) == 1


def test_heavy_query_keeps_heavy():
    s = _settings(_ROUTES, diff_on=True)
    stage, stubs = _build(s)
    out = stage._do_complete("sys", "按区域看各维度销售占比并做环比对比，每个区域排名",
                             stage="reporter")
    assert out == "ok-heavy"
    assert len(stubs["light"].calls) == 0


def test_no_light_pool_keeps_heavy():
    routes = [{"model": "heavy-x", "base_url": "http://x", "api_key": "kx",
               "priority": 0, "weight": 1, "tier": "heavy"}]
    s = _settings(routes, diff_on=True)
    stage, stubs = _build(s)
    out = stage._do_complete("sys", "本月总销售额是多少", stage="analyst")
    # light 池未配置 -> 不降档（降了也会回退 legacy，无意义）
    assert out == "ok-heavy"


def test_switch_off_keeps_heavy_for_light_query():
    s = _settings(_ROUTES, diff_on=False)
    stage, stubs = _build(s)
    out = stage._do_complete("sys", "本月总销售额是多少", stage="analyst")
    assert out == "ok-heavy"


def test_light_stage_unaffected():
    s = _settings(_ROUTES, diff_on=True)
    stage, stubs = _build(s)
    out = stage._do_complete("sys", "本月总销售额是多少", stage="planner")
    # planner 本就是 light，且难度路由只作用于 analyst/reporter
    assert out == "ok-light"


def test_failure_escalates_to_light():
    s = _settings(_ROUTES, diff_on=True, escalate=True)
    stage, stubs = _build(s)
    # 强制 heavy 失败
    stage._tier_routers["heavy"] = _StubLLM("heavy", fail=True)
    out = stage._do_complete("sys", "按区域销售占比排名", stage="analyst")
    assert out == "ok-light"
    assert len(stubs["light"].calls) == 1


def test_failure_without_light_reraises():
    routes = [{"model": "heavy-x", "base_url": "http://x", "api_key": "kx",
               "priority": 0, "weight": 1, "tier": "heavy"}]
    s = _settings(routes, diff_on=True, escalate=True)
    stage, _ = _build(s)
    stage._tier_routers["heavy"] = _StubLLM("heavy", fail=True)
    try:
        stage._do_complete("sys", "按区域销售占比排名", stage="analyst")
        assert False, "should have raised"
    except RuntimeError:
        pass


def test_is_light_query_pure_function():
    """_is_light_query 不读写跨请求状态（并发安全的前提）。"""
    from app.infrastructure.llm.stage_router import _is_light_query
    assert _is_light_query("本月总销售额") is True
    assert _is_light_query("按区域看各维度占比环比排名") is False
    assert _is_light_query("x" * 500) is False
