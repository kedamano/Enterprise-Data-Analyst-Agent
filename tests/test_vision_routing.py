"""ROUTE/01：视觉 fallback 路由测试。

覆盖：① 开关默认关；② 关闭时 vision 走 heavy（向后兼容）；③ 开启 + 配了 vision
tier → 走 vision 池；④ 开启 + 未配 vision tier → 回退 heavy；⑤ 开启 + heavy 也
未配 → 回退 legacy；⑥ ``_resolve_tier`` 纯函数行为。
"""
from __future__ import annotations

from unittest.mock import patch

from app.config import Settings
from app.infrastructure.llm.router import BaseLLM


class _StubLLM(BaseLLM):
    """记录 vision / complete 调用的极简 LLM 桩。"""

    def __init__(self, name: str = "stub") -> None:
        self.name = name
        self.calls: list[dict] = []
        self.vision_calls: list[dict] = []

    def _do_complete(self, system, user, stage="", json_mode=False, temperature=None) -> str:
        self.calls.append({"stage": stage})
        return f"ok-{self.name}"

    def vision(self, system, user, image_paths, stage="vision", json_mode=False,
               temperature=None) -> str:
        self.vision_calls.append({"stage": stage, "image_paths": image_paths})
        return f"vision-{self.name}"


def _settings(routes: list[dict], vision_on: bool = False) -> Settings:
    return Settings(
        llm_routes=routes,
        llm_api_key="sk-dummy",
        mock_llm=False,
        vision_routing_enabled=vision_on,
    )


def test_default_vision_routing_disabled():
    """配置默认：vision_routing_enabled=False。"""
    s = Settings(llm_api_key="sk-dummy", mock_llm=False)
    assert s.vision_routing_enabled is False


def test_route_for_input_image_returns_vision():
    from app.infrastructure.llm.stage_router import route_for_input

    assert route_for_input(True, current_tier="heavy") == "vision"
    assert route_for_input(False, current_tier="heavy") == "heavy"
    assert route_for_input(False, current_tier="light") == "light"


def test_stage_model_tier_vision_entry_exists():
    """开关关：vision stage 归 heavy tier（旧行为）。"""
    from app.infrastructure.llm.stage_router import _resolve_tier

    s = _settings([], vision_on=False)
    assert _resolve_tier(s, "vision") == "heavy"
    assert _resolve_tier(s, "image_analyze") == "heavy"
    assert _resolve_tier(s, "analyst") == "heavy"
    assert _resolve_tier(s, "planner") == "light"


def test_resolve_tier_vision_enabled():
    """开关开：vision / image_analyze 归 vision tier。"""
    from app.infrastructure.llm.stage_router import _resolve_tier

    s = _settings([], vision_on=True)
    assert _resolve_tier(s, "vision") == "vision"
    assert _resolve_tier(s, "image_analyze") == "vision"
    # 非 vision stage 不受开关影响
    assert _resolve_tier(s, "analyst") == "heavy"
    assert _resolve_tier(s, "planner") == "light"


def test_vision_goes_heavy_when_disabled():
    """开关关：vision() 强制走 heavy 池（向后兼容既有测试语义）。"""
    routes = [
        {"model": "cheap-a", "base_url": "http://a", "api_key": "ka",
         "priority": 0, "weight": 1, "tier": "light"},
        {"model": "heavy-x", "base_url": "http://x", "api_key": "kx",
         "priority": 0, "weight": 1, "tier": "heavy"},
    ]
    settings = _settings(routes, vision_on=False)

    with patch("app.infrastructure.llm.stage_router.RouterLLM") as MockRouterLLM:
        fake_light = _StubLLM("light")
        fake_heavy = _StubLLM("heavy")
        built: list[str] = []

        def _from_configs(configs, st):
            models = {c.model for c in configs}
            if "heavy-x" in models:
                built.append("heavy")
                return fake_heavy
            built.append("light")
            return fake_light

        MockRouterLLM.from_configs.side_effect = _from_configs

        from app.infrastructure.llm.stage_router import StageLLM
        stage = StageLLM(settings)

        result = stage.vision("sys", "user", image_paths=["/tmp/img.png"],
                              stage="vision", json_mode=True)
        assert result == "vision-heavy"
        assert len(fake_heavy.vision_calls) == 1
        assert len(fake_light.vision_calls) == 0
        # 开关关：不应初始化 vision tier
        assert "vision" not in stage._tier_routers


def test_vision_goes_vision_tier_when_enabled():
    """开关开 + 配了 vision tier：vision() 走 vision 池。"""
    routes = [
        {"model": "cheap-a", "base_url": "http://a", "api_key": "ka",
         "priority": 0, "weight": 1, "tier": "light"},
        {"model": "heavy-x", "base_url": "http://x", "api_key": "kx",
         "priority": 0, "weight": 1, "tier": "heavy"},
        {"model": "qwen-vl", "base_url": "http://v", "api_key": "kv",
         "priority": 0, "weight": 1, "tier": "vision"},
    ]
    settings = _settings(routes, vision_on=True)

    with patch("app.infrastructure.llm.stage_router.RouterLLM") as MockRouterLLM:
        stubs = {
            "light": _StubLLM("light"),
            "heavy": _StubLLM("heavy"),
            "vision": _StubLLM("vision"),
        }

        def _from_configs(configs, st):
            models = {c.model for c in configs}
            for tier in ("light", "heavy", "vision"):
                if any(m in models for m in (tier + "-x", "qwen-vl") if tier == "vision") \
                        or (tier == "light" and "cheap-a" in models) \
                        or (tier == "heavy" and "heavy-x" in models):
                    return stubs[tier]
            return _StubLLM("unknown")

        MockRouterLLM.from_configs.side_effect = _from_configs

        from app.infrastructure.llm.stage_router import StageLLM
        stage = StageLLM(settings)

        assert "vision" in stage._tier_routers
        result = stage.vision("sys", "user", image_paths=["/tmp/img.png"],
                              stage="vision", json_mode=True)
        assert result == "vision-vision"
        assert len(stubs["vision"].vision_calls) == 1
        assert len(stubs["heavy"].vision_calls) == 0
        assert len(stubs["light"].vision_calls) == 0


def test_vision_falls_back_to_heavy_when_vision_tier_missing():
    """开关开但未配 vision tier：vision() 回退 heavy（不崩）。"""
    routes = [
        {"model": "cheap-a", "base_url": "http://a", "api_key": "ka",
         "priority": 0, "weight": 1, "tier": "light"},
        {"model": "heavy-x", "base_url": "http://x", "api_key": "kx",
         "priority": 0, "weight": 1, "tier": "heavy"},
    ]
    settings = _settings(routes, vision_on=True)

    with patch("app.infrastructure.llm.stage_router.RouterLLM") as MockRouterLLM:
        fake_light = _StubLLM("light")
        fake_heavy = _StubLLM("heavy")

        def _from_configs(configs, st):
            models = {c.model for c in configs}
            if "heavy-x" in models:
                return fake_heavy
            return fake_light

        MockRouterLLM.from_configs.side_effect = _from_configs

        from app.infrastructure.llm.stage_router import StageLLM
        stage = StageLLM(settings)

        # 开关开但没有 vision 池：vision() 仍能用，走 heavy
        result = stage.vision("sys", "user", image_paths=["/tmp/i.png"],
                              stage="vision")
        assert result == "vision-heavy"
        assert len(fake_heavy.vision_calls) == 1


def test_vision_falls_back_to_legacy_when_no_heavy():
    """开关开 + 无 vision 池 + 无 heavy 池：vision() 走 legacy。"""
    routes = [
        {"model": "cheap-a", "base_url": "http://a", "api_key": "ka",
         "priority": 0, "weight": 1, "tier": "light"},
    ]
    settings = _settings(routes, vision_on=True)

    with patch("app.infrastructure.llm.stage_router.RouterLLM") as MockRouterLLM, \
         patch("app.infrastructure.llm.stage_router.OpenAILLM") as MockOpenAILLM:
        MockRouterLLM.from_configs.return_value = _StubLLM("light")
        fake_legacy = _StubLLM("legacy")
        MockOpenAILLM.return_value = fake_legacy

        from app.infrastructure.llm.stage_router import StageLLM
        stage = StageLLM(settings)

        result = stage.vision("sys", "user", image_paths=["/tmp/i.png"],
                              stage="vision")
        assert result == "vision-legacy"
        assert len(fake_legacy.vision_calls) == 1
