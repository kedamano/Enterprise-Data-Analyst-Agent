"""REVIEW/01：同行评审子 Agent（第二意见）。

主 Agent 产出报告后，委托一个**独立上下文**的评审 Agent 对报告做证据对齐 /
口径一致性 / 过度推断 / 遗漏风险四项检查，产出结构化评审结论，作为
「同行评审」小节附加到报告末尾。

设计要点：
- **fail-open**：评审失败绝不打断主报告交付（``review_fail_open``）。
- **可观测**：评审结论写入 ``state.metadata["review"]``，API 层透出。
- **开关**：``review_enabled``（默认 False），Mock LLM 下自动跳过。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from ....config import get_settings
from ...prompts import build_system_message, build_user_message
from ....infrastructure.llm.router import get_llm

logger = logging.getLogger(__name__)

_DEFAULT_MAX_CHARS = 6000


def _parse_review(raw: str) -> dict[str, Any] | None:
    """从模型输出里抠出合法 JSON；抠不出返回 None（fail-open）。"""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    # 容错：模型可能包了 ```json ... ``` 或前后有多余文本
    if s.startswith("```"):
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:]
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(s[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict) or "verdict" not in obj:
        return None
    # 字段归一化：缺省补空，非法值降级
    obj.setdefault("issues", [])
    obj.setdefault("suggestions", [])
    try:
        obj["confidence"] = max(0.0, min(1.0, float(obj.get("confidence", 0.0))))
    except (ValueError, TypeError):
        obj["confidence"] = 0.0
    return obj


def run_review(state) -> dict[str, Any] | None:
    """对 ``state.report`` 做同行评审，返回结构化结论；失败返回 None。

    仅在 ``review_enabled=True`` 且非 Mock LLM 时由 ``run_reporter`` 调用。
    """
    settings = get_settings()
    if not settings.review_enabled:
        return None
    if settings.use_mock_llm:
        return None
    report = (state.report or "").strip()
    if not report:
        return None

    # 证据：复用 reporter 的证据抽取（同样的真实数字来源）
    try:
        from .nodes import _report_evidence
        evidence = _report_evidence(state)
    except Exception:
        evidence = []

    max_chars = getattr(settings, "review_prompt_chars", _DEFAULT_MAX_CHARS)
    payload = {
        "report": report[:max_chars],
        "evidence": evidence,
    }
    try:
        llm = get_llm()
        system = build_system_message("reviewer", with_persona=None)
        user = build_user_message(
            "请对 task_context 中的报告做同行评审，输出规定的 JSON。",
            payload,
        )
        raw = llm.complete(system, user, stage="reviewer", json_mode=True)
        parsed = _parse_review(raw)
        if parsed is None:
            logger.warning("reviewer 输出无法解析为评审 JSON，已跳过（fail-open）")
            return None
        return parsed
    except Exception as exc:  # noqa: BLE001 — fail-open 是设计目标
        if getattr(settings, "review_fail_open", True):
            logger.warning("reviewer 调用失败，已跳过（fail-open）: %s", exc)
            return None
        raise


def render_review_block(review: dict[str, Any]) -> str:
    """把评审结论渲染成 Markdown 小节，附到报告末尾。"""
    verdict_cn = {
        "approve": "通过",
        "approve_with_notes": "通过（附注）",
        "revise": "建议修订",
    }.get(review.get("verdict", ""), review.get("verdict", "未知"))
    lines = ["", "---", "", "## 同行评审（第二意见）", "", f"**评审结论**：{verdict_cn}"]
    issues = review.get("issues") or []
    if issues:
        lines += ["", "**发现的问题**："]
        for it in issues:
            sev = it.get("severity", "low")
            lines.append(f"- [{sev}] ({it.get('type', 'other')}) {it.get('detail', '')}")
    sugg = review.get("suggestions") or []
    if sugg:
        lines += ["", "**改进建议**："]
        lines += [f"- {s}" for s in sugg]
    conf = review.get("confidence")
    if conf is not None:
        lines += ["", f"*评审置信度：{conf:.2f}*"]
    return "\n".join(lines)


def run_blind_review(state) -> dict[str, Any] | None:
    """REV/02：盲评 —— 评审员**只看 evidence 不看 report**，独立给第二意见。

    断在哪：``run_review`` 让评审员对着报告挑刺，口径会被报告带跑；盲评只喂 evidence，
    让它独立写"如果只看这些数据，我会得出什么结论 / 指出什么风险"，再与主报告对比。
    暴露的是报告**漏说什么**（missed_signal），而不是"说错了什么"。

    开关：``blind_review_enabled``（默认关），且**必须**同时 ``review_enabled=True``。
    fail-open：任何异常返回 None，绝不打断主报告交付。
    """
    settings = get_settings()
    if not getattr(settings, "blind_review_enabled", False):
        return None
    if not settings.review_enabled:
        return None
    if settings.use_mock_llm:
        return None
    try:
        from .nodes import _report_evidence
        evidence = _report_evidence(state)
    except Exception:
        evidence = []
    if not evidence:
        return None

    max_chars = getattr(settings, "review_prompt_chars", _DEFAULT_MAX_CHARS)
    # 只喂 evidence，把 report 字段显式置空（模型看到的 payload 里没有主报告）
    payload = {
        "report": "",
        "evidence": evidence,
        "blind": True,
    }
    try:
        llm = get_llm()
        system = build_system_message("reviewer", with_persona=None)
        user = build_user_message(
            "请只根据 task_context 中的 evidence（不含 report）做**盲评**："
            "独立给出你会得出的结论与风险提示，输出规定的 JSON。",
            payload,
        )
        raw = llm.complete(system, user, stage="reviewer", json_mode=True)
        parsed = _parse_review(raw)
        if parsed is None:
            logger.warning("盲评输出无法解析为评审 JSON，已跳过（fail-open）")
            return None
        parsed["blind"] = True
        return parsed
    except Exception as exc:  # noqa: BLE001 — fail-open
        if getattr(settings, "review_fail_open", True):
            logger.warning("盲评调用失败，已跳过（fail-open）: %s", exc)
            return None
        raise


def render_blind_review_block(blind: dict[str, Any]) -> str:
    """把盲评结论渲染成 Markdown 小节（与同行评审并列，明确标"盲评"）。"""
    verdict_cn = {
        "approve": "通过",
        "approve_with_notes": "通过（附注）",
        "revise": "建议修订",
    }.get(blind.get("verdict", ""), blind.get("verdict", "未知"))
    lines = ["", "---", "", "## 盲评（Blind Review · 仅证据）", "",
             f"**盲评结论**：{verdict_cn}",
             "", "*评审员仅看到 evidence，未看到主报告正文；结论用于暴露主报告可能"
             "遗漏的信号。*"]
    issues = blind.get("issues") or []
    if issues:
        lines += ["", "**独立发现**："]
        for it in issues:
            sev = it.get("severity", "low")
            lines.append(f"- [{sev}] ({it.get('type', 'other')}) {it.get('detail', '')}")
    sugg = blind.get("suggestions") or []
    if sugg:
        lines += ["", "**补充建议**："]
        lines += [f"- {s}" for s in sugg]
    conf = blind.get("confidence")
    if conf is not None:
        lines += ["", f"*盲评置信度：{conf:.2f}*"]
    return "\n".join(lines)
