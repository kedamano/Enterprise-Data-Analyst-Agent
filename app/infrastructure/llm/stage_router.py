"""Stage-Aware tiered LLM routing.

Routes each analysis stage to an appropriate model *tier* (cost / capability
band) instead of using the same model for everything.  Expected savings:
analyst / reporter use expensive strong models for quality; context / planner
/ executor / reflection use cheap fast models, cutting token cost 60-80%.

Tier resolution:
* Each entry in ``LLM_ROUTES`` may carry a ``tier`` field ("light" / "heavy").
* Entries without ``tier`` are classified as "legacy" (backwards-compatible).
* If a requested tier has no matching provider, we fall back to legacy,
  then to a single ``OpenAILLM`` — existing configs are unaffected.
"""
from __future__ import annotations

import logging
from typing import Optional

from ...config import Settings
from .model_router import ModelConfig, RouterLLM, parse_routes
from .router import BaseLLM, OpenAILLM

logger = logging.getLogger("da.llm")

# stage -> tier (decides which model pool to use)
# ROUTE/01：视觉 fallback 走独立 tier（vision），不与 light/heavy 混用——
# vision 模型（如 gpt-4o / qwen-vl）成本与能力都与纯文本模型不同档，混用会让
# vision 调用挤进 heavy 池、纯文本调用被 vision 模型接走。
# 关键词触发：路由到 vision tier 的 stage 集合（默认仅 vision / image_analyze）。
STAGE_MODEL_TIER: dict[str, str] = {
    "context":     "light",
    "planner":     "light",
    "executor":    "light",
    "analyst":     "heavy",
    "reflection":  "light",
    "reporter":    "heavy",
    # ROUTE/01：vision 请求默认走 vision tier（vision_routing_enabled=True 时）。
    "vision":        "vision",
    "image_analyze": "vision",
    # fallback for unknown stages
    "__default__": "heavy",
}


def _tier_providers(settings: Settings, tier: str) -> list[ModelConfig]:
    """Filter ``llm_routes`` for entries whose ``tier`` field matches *tier*.

    * Entries **without** a ``tier`` field are classified as "legacy" (for
      backward compatibility with existing configs).
    * If *tier* has no matching entries, falls back to the legacy pool.
    * If there is no legacy pool, returns an empty list — ``StageLLM`` will
      then use its built-in ``_legacy`` ``OpenAILLM`` (which itself uses
      ``llm_model``), preserving the documented "单模型" ultimate fallback.
    * Users who never set ``tier`` are completely unaffected.
    * ROUTE/01：``tier`` 现支持三档 "light" / "heavy" / "vision"。
    """
    routes = parse_routes(settings.llm_routes)
    if not routes:
        return []

    # Separate entries that declare a tier from legacy ones (no tier field).
    # Keep (ModelConfig, raw_dict) pairs so we can filter by the original tier field.
    tiered: list[tuple[ModelConfig, str]] = []
    legacy: list[ModelConfig] = []
    for d in routes:
        if not isinstance(d, dict):
            continue
        mc = ModelConfig.from_dict(d, settings)
        entry_tier = d.get("tier")
        if entry_tier is None:
            legacy.append(mc)
        else:
            tiered.append((mc, entry_tier))

    # Filter the tiered pool by the requested band.
    matched = [mc for mc, t in tiered if t == tier]

    if matched:
        return matched

    # Fallback: legacy entries (no tier field at all).
    if legacy:
        return legacy

    # No tier match and no legacy pool -> empty; StageLLM falls back to _legacy.
    return []


def _resolve_tier(settings: Settings, stage: str) -> str:
    """按 stage + 开关决定 tier；vision_routing_enabled=False 时 vision 走 heavy（旧行为）。

    ROUTE/01：``vision_routing_enabled`` 默认关——关闭时 vision / image_analyze
    请求仍归 heavy 池（与改造前完全一致）；开启时才归 vision 池，允许用户单独
    配置一个 vision 模型档位（如便宜的 qwen-vl）而不影响纯文本 tier。
    """
    tier = STAGE_MODEL_TIER.get(stage, STAGE_MODEL_TIER["__default__"])
    if tier == "vision" and not getattr(settings, "vision_routing_enabled", False):
        # 视觉路由关闭：回退到 heavy（旧行为，保持向后兼容）
        return "heavy"
    return tier


def route_for_input(has_image: bool, current_tier: str = "heavy") -> str:
    """ROUTE/03: pure input-based vision fallback.

    Returns ``"vision"`` when the request contains an image and vision routing is
    enabled. This helper does not read global settings, so callers can decide
    whether to enable it and tests can verify the mapping independently.
    """
    return "vision" if has_image else current_tier


# ROUTE/02：判"轻量 query"的启发式。只在 difficulty_routing_enabled 时，
# 对默认 heavy 的 analyst/reporter 生效——query 形态简单 → 降到 light 省成本。
# 关键设计：纯函数 + 进程零状态。StageLLM 是进程级单例，任何按 query 存
# 状态的做法都会跨请求污染（并发下 A 的 query 影响 B 的档位）。这里每次
# 调用只依赖当前传入文本，天然并发安全。
_LIGHT_HINTS = ("和", "对比", "趋势", "预测", "为什么", "归因", "拆解", "多维度", "各维度")
_HEAVY_HINTS = (
    "占比", "top", "排名", "分组", "环比", "同比", "分布", "相关性", "异常",
    "每个", "按月", "按周", "按天", "按区域", "细分",
)


def _is_light_query(text: str) -> bool:
    """启发式判档：简单 query 返回 True。纯计算，不读不写任何跨请求状态。"""
    t = str(text or "")
    # 长文本 / 多问句 → 重
    if len(t) > 400 or t.count("？") + t.count("?") > 1:
        return False
    if any(h in t for h in _LIGHT_HINTS) and not any(h in t for h in _HEAVY_HINTS):
        return True
    # 单指标点查（很短、无重特征）视为轻
    return len(t) <= 30 and not any(h in t for h in _HEAVY_HINTS)


def _difficulty_tier(settings: Settings, stage: str, tier: str, user: str) -> str:
    """ROUTE/02：difficulty_routing_enabled 时对 analyst/reporter 判轻量档。

    仅当该 stage 原本路由到 heavy，且配置了 light 池，且 query 形态轻量时，
    才降到 light（省钱）。其余情况一律保持原 tier——不破坏现有路由语义。
    """
    if not getattr(settings, "difficulty_routing_enabled", False):
        return tier
    if tier != "heavy" or stage not in ("analyst", "reporter"):
        return tier
    if not _tier_providers(settings, "light"):
        # 没配 light 池，降了也没意义（会回退 legacy）
        return tier
    return "light" if _is_light_query(user) else "heavy"


class StageLLM(BaseLLM):
    """Tiered LLM router that picks a model pool based on the analysis stage.

    Initialises an internal ``RouterLLM`` per tier ("light" / "heavy") from
    the matching ``llm_routes`` entries.  ``vision()`` always uses the heavy
    tier (vision models are inherently expensive / capable).

    If a requested tier has no provider configuration, falls back to a plain
    ``OpenAILLM`` so that unusual stage names still work.
    """

    def __init__(self, settings: Settings) -> None:
        # ROUTE/01：保存 settings 引用，供 _resolve_tier 读取 vision_routing_enabled。
        self._settings_ref = settings
        self._tier_routers: dict[str, BaseLLM] = {}
        # ROUTE/01：vision tier 仅在开关开启时初始化，未配置时仍回退 heavy/legacy。
        _tiers = ("light", "heavy", "vision") if getattr(
            settings, "vision_routing_enabled", False) else ("light", "heavy")
        for tier in _tiers:
            providers = _tier_providers(settings, tier)
            if providers:
                self._tier_routers[tier] = RouterLLM.from_configs(providers, settings)
                logger.info("StageLLM: '%s' tier initialised with %d provider(s)",
                            tier, len(providers))
        # Legacy fallback (single OpenAILLM when no tier matches at all).
        self._legacy = OpenAILLM(settings)

    def _do_complete(
        self,
        system: str,
        user: str,
        stage: str = "",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        tier = _resolve_tier(settings=self._settings_ref, stage=stage)
        # ROUTE/02：难度路由——轻量 query 的 analyst/reporter 可降到 light（纯函数判档）。
        tier = _difficulty_tier(self._settings_ref, stage, tier, user)
        router = self._tier_routers.get(tier)
        if router is None:
            # No matching config for this tier -> legacy fallback.
            logger.debug("StageLLM: tier '%s' has no providers, using legacy", tier)
            return self._legacy._do_complete(system, user, stage, json_mode, temperature)
        try:
            return router._do_complete(system, user, stage, json_mode, temperature)
        except Exception:
            # ROUTE/02 失败自动降档：heavy 挂了且配置了 light 池 → 降一档重试一次。
            # 只对 heavy 生效（light 已是最低 tier）；仍失败则向上抛，交给上层既有降级链。
            if (tier == "heavy" and getattr(self._settings_ref, "difficulty_escalate_on_failure", True)
                    and self._tier_routers.get("light")):
                logger.warning("StageLLM: heavy tier failed on stage '%s', escalating down to light", stage)
                return self._tier_routers["light"]._do_complete(
                    system, user, stage, json_mode, temperature)
            raise

    def vision(
        self,
        system: str,
        user: str,
        image_paths: list[str],
        stage: str = "vision",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        """ROUTE/01：vision 请求按开关归 vision 或 heavy 池。

        vision_routing_enabled=False（默认）：与旧行为一致，走 heavy 池；
        vision_routing_enabled=True：走 vision 池（未配置时回退 heavy/legacy）。
        """
        tier = _resolve_tier(settings=self._settings_ref, stage=stage)
        router = self._tier_routers.get(tier)
        if router is None:
            # vision tier 未配置 → 回退 heavy → 仍无 → legacy
            heavy = self._tier_routers.get("heavy")
            if heavy:
                return heavy.vision(system, user, image_paths, stage, json_mode, temperature)
            return self._legacy.vision(system, user, image_paths, stage, json_mode, temperature)
        # RouterLLM.vision 在 vision tier 上仍可用（多模态模型天然支持）
        return router.vision(system, user, image_paths, stage, json_mode, temperature)
