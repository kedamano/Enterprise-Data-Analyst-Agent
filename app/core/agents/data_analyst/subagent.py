"""SUBAGENT/01：真·子 agent 独立上下文委托（借鉴 learn-claude-code s06 subagent）。

断在哪：
- ``experts.py`` 是「**同上下文换 persona**」——专家读的是主 pipeline 的全部 state，
  只是 system prompt 换了人设，并未隔离上下文。
- ``review.py`` 盲评**有**独立上下文，但只覆盖「报告评审」一个点。

本模块补一个**通用**子 agent 委托：为每个委托任务开一个**全新上下文**（只喂任务
brief + 必要证据切片），与主 pipeline 上下文完全隔离，产出结构化结论并入
``state.metadata["subagents"]``。Claude Code 的 subagent 价值正在于：
①隔离上下文防污染（子任务的大量中间 token 不进主上下文）②可并行③可指定不同模型 tier。

三条纪律：
- **默认关**：``subagent_delegation_enabled=False``，非 mock 才真正调 LLM。
- **fail-open**：子 agent 故障返回 ``{"ok": False, "error": ...}``，绝不打断主流程。
- **上下文最小化**：只传任务明确需要的 brief/证据，不整包 state（这是"独立"的意义）。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from ....config import get_settings

logger = logging.getLogger("da.agents.subagent")


def _parse_json(raw: str) -> Optional[dict[str, Any]]:
    """从模型输出抠出合法 JSON 对象；抠不出返回 None。"""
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
    return obj if isinstance(obj, dict) else None


def run_subagent(
    task_brief: str,
    *,
    evidence: Optional[list[Any]] = None,
    persona: str = "",
    tier: Optional[str] = None,
    max_chars: Optional[int] = None,
) -> dict[str, Any]:
    """运行一个**独立上下文**的子 agent，返回结构化结论。

    参数：
    - ``task_brief``：任务描述（要它做什么、输出什么结构）。
    - ``evidence``：明确需要的证据切片（不传整包 state）。
    - ``persona``：可选 persona 描述（叠加在 system 上）。
    - ``tier``：可选模型 tier（如 "light"）；None 用默认路由。

    返回 ``{"ok": bool, "result": {...}, "error": str | None, "chars": int}``。
    故障一律 ``ok=False``（fail-open），调用方决定是否降级。
    """
    settings = get_settings()
    max_c = int(max_chars or getattr(settings, "subagent_max_chars", 6000) or 6000)
    out: dict[str, Any] = {"ok": False, "result": {}, "error": None, "chars": 0}

    # 参数校验先于模式短路：空 brief 是调用方契约错误，无论开关/mock 状态都应如实报出，
    # 而不是被 "subagent_delegation_enabled=False" / "mock llm" 掩盖（否则调用方拿不到
    # 真实失败原因，无法区分"没开开关"和"传错了参数"）。
    if not task_brief or not str(task_brief).strip():
        out["error"] = "empty task_brief"
        return out
    if not getattr(settings, "subagent_delegation_enabled", False):
        out["error"] = "subagent_delegation_enabled=False"
        return out
    if settings.use_mock_llm:
        out["error"] = "mock llm"
        return out

    # 上下文最小化：只装 brief + 证据切片，截断到 max_chars
    payload: dict[str, Any] = {"task": str(task_brief)[:max_c]}
    if evidence:
        slim: list[Any] = []
        budget = max_c
        for item in evidence:
            text = item if isinstance(item, str) else json.dumps(
                item, ensure_ascii=False, default=str)
            if budget <= 0:
                break
            cut = text[:min(len(text), budget)]
            slim.append(cut)
            budget -= len(cut)
        payload["evidence"] = slim

    try:
        from ....infrastructure.llm.router import get_llm
        from ...prompts import build_user_message
        system = "你是被委托的子 agent，独立完成给定任务并输出结构化 JSON 结论。"
        if persona:
            system += f"\n\n persona：{str(persona)[:500]}"
        llm = get_llm()
        user = build_user_message(
            "请完成 task_context 中的委托任务，输出结构化 JSON。", payload)
        raw = llm.complete(system, user, stage="subagent", json_mode=True)
        parsed = _parse_json(raw)
        if parsed is None:
            out["error"] = "子 agent 输出无法解析为 JSON"
            return out
        out["ok"] = True
        out["result"] = parsed
        out["chars"] = len(json.dumps(parsed, ensure_ascii=False, default=str))
        return out
    except Exception as exc:  # noqa: BLE001 — fail-open
        out["error"] = str(exc)[:300]
        logger.warning("子 agent 委托失败（fail-open）: %s", exc)
        return out


def record_subagent(state: Any, name: str, result: dict[str, Any]) -> None:
    """把一次子 agent 结果写入 state.metadata["subagents"]（有界，最多 20 条）。"""
    try:
        meta = getattr(state, "metadata", None)
        if not isinstance(meta, dict):
            return
        agents = meta.setdefault("subagents", [])
        if not isinstance(agents, list):
            return
        agents.append({"name": name, **result})
        del agents[:-20]  # 有界：只留最近 20 条
    except Exception:
        pass
