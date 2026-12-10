"""GOALJUDGE/01：独立 Goal 判官（反早停，借鉴 learn-claude-code s17）。

断在哪：Reflection **既当执行者又当裁判** —— 它写 quality_notes、判 REPLAN，而它的
``decision`` 直接决定终态（PASS/FAIL/REPLAN）。自我评审有个已知偏差：模型倾向认为
「我做的够了」（早停），尤其当已跑过多轮 REPLAN、token 成本已经很高时。s17 的
insight 是：**目标达成判定要由独立上下文的判官做，而不是执行者自评**。

本模块：Reporter 定稿前，由一个**独立上下文**的判官复核三件事：
1. 目标是否真被回答（不是"看起来答了"）；
2. 关键证据是否齐（目标要的数字/对比/口径都在）；
3. 是否有未披露的重大缺口。

判官只看目标 + findings + evidence 摘要（不看完整报告正文，避免被报告带跑），
产出结构化 verdict。``verdict != satisfied`` 且 goal-judge 额度未用尽 → 追加一轮
REPLAN（额度独立于 state.max_replans，防无限循环）。

三条纪律：
- **默认关**：``goal_judge_enabled=False``，且非 mock 才生效。
- **fail-open**：判官故障 → 返回 satisfied（不追加 REPLAN），绝不打断交付。
- **独立上下文**：判官的 payload 只含目标 + 精简证据，不含完整 state / 报告正文，
  与主 pipeline 上下文隔离（这是"独立"的关键）。
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from pydantic import BaseModel, Field

from ....config import get_settings

logger = logging.getLogger("da.agents.goal_judge")


class GoalVerdict(BaseModel):
    """判官结构化结论。"""

    satisfied: bool = True          # 目标是否真被达成
    confidence: float = 0.0
    reasons: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)   # 缺什么证据/维度
    next_objectives: list[str] = Field(default_factory=list)  # 建议下一轮目标


def _goal_text(state: Any) -> str:
    plan = getattr(state, "plan", None)
    goal = (getattr(plan, "goal", "") or "").strip() if plan else ""
    return goal or (getattr(state, "user_query", "") or "").strip()


def _evidence_brief(state: Any, *, max_items: int = 8) -> list[str]:
    """精简证据清单（目标 + findings + 关键数值），独立上下文只看这些。"""
    out: list[str] = []
    analysis = getattr(state, "analysis", None)
    for f in (getattr(analysis, "findings", None) or [])[:max_items]:
        if hasattr(f, "finding"):
            out.append(str(getattr(f, "finding", ""))[:200])
        elif isinstance(f, dict):
            out.append(str(f.get("finding") or f.get("title") or "")[:200])
    return [x for x in out if x]


def _parse_verdict(raw: str) -> Optional[GoalVerdict]:
    """从模型输出抠出 GoalVerdict JSON；抠不出返回 None（fail-open）。"""
    import json
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:]
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(s[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    try:
        obj["confidence"] = max(0.0, min(1.0, float(obj.get("confidence", 0.0))))
    except (ValueError, TypeError):
        obj["confidence"] = 0.0
    for k in ("reasons", "missing", "next_objectives"):
        if not isinstance(obj.get(k), list):
            obj[k] = []
    try:
        return GoalVerdict(**obj)
    except Exception:
        return None


def judge_goal(state: Any) -> Optional[GoalVerdict]:
    """独立判官复核目标达成度。返回 None 表示判官跳过/故障（fail-open，不追加 REPLAN）。"""
    settings = get_settings()
    if not getattr(settings, "goal_judge_enabled", False):
        return None
    if settings.use_mock_llm:
        return None
    goal = _goal_text(state)
    if not goal:
        return None
    findings = _evidence_brief(state)
    payload = {
        "goal": goal,
        "user_query": getattr(state, "user_query", ""),
        "findings": findings,
        "tool_step_count": len(getattr(state, "tool_results", []) or []),
        "replan_count": getattr(state, "replan_count", 0),
    }
    try:
        from ...prompts import build_user_message
        from ....infrastructure.llm.router import get_llm
        llm = get_llm()
        system = (
            "你是独立的目标达成判官。不要看主报告正文，只根据目标与 findings 清单判定：\n"
            "①目标是否真被回答（不是看起来答了）②关键证据是否齐 ③是否有未披露的重大缺口。\n"
            "输出 JSON：{satisfied: bool, confidence: float, reasons: [], missing: [], "
            "next_objectives: []}。宁可严格不可宽松——但只有在确有实质缺口时才判 unsatisfied，"
            "避免为小事追加无谓的一轮。"
        )
        user = build_user_message(
            "请判定当前分析是否真正达成了目标，输出规定的 JSON。", payload)
        raw = llm.complete(system, user, stage="goal_judge", json_mode=True)
        return _parse_verdict(raw)
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.warning("goal judge 调用失败（fail-open）: %s", exc)
        return None


def should_replan_from_judge(state: Any, verdict: Optional[GoalVerdict]) -> tuple[bool, str]:
    """判官 verdict → 是否追加一轮 REPLAN。

    规则：verdict 非空 且 not satisfied 且 goal-judge 独立额度未用尽 → True。
    额度：state.metadata["goal_judge_replans"] < goal_judge_max_extra_replans。
    """
    if verdict is None or verdict.satisfied:
        return False, ""
    settings = get_settings()
    max_extra = int(getattr(settings, "goal_judge_max_extra_replans", 1) or 1)
    meta = getattr(state, "metadata", {}) or {}
    used = int(meta.get("goal_judge_replans", 0) or 0)
    if used >= max_extra:
        return False, "goal-judge 额度已用尽"
    return True, "; ".join(verdict.missing[:3]) or "判官判定目标未完全达成"
