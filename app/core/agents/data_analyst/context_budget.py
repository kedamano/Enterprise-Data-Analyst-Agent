"""CONTEXT-BUDGET/01：planner / context 阶段的**总**上下文预算协调。

为什么需要它（真实回归）
------------------------
每个能力来源**各自**有预算（渐进式披露 6000、技能正文 8000、MCP 描述**无上限**），
但**没人对总量负责**。接入本地预制的 MCP server（3 个 sqlite-explorer 工具，
其中 ``describe_table`` 的描述 434 字符）之后，planner 的 ``task_context``
从约 4979 字符涨到 6261 字符，突破
``tests/test_plan_sql_contract.py::test_planner_context_carries_discovered_schema``
钉的 ``< 6000`` 契约（context 阶段同样超：6867）。

这不是"再放宽一点阈值"能解决的 —— 第三方 MCP 描述的长度**不受我们控制**，
每多接一个 server 就再涨一截。缺的是**总量协调器**。

三层设计
--------
1. **优先级固定**（价值从高到低，裁剪顺序**从低到高**）：
   结构事实（schema / 方言 / 语义模板 / 工具调用契约）——**永不裁剪**
   > 用户勾选的技能正文（显式意图）
   > 自动命中的能力详情（披露块；命中的指标模板已在 semantic_constraints 里给了）
   > 第三方 MCP 工具描述（**长度不受我们控制**的工具名之外的"说明书"）
   > 辅助信息（长期记忆 / 可用表 / 降级风险）；
2. **裁剪显式**：按 Markdown 小节**整体**裁（不把一条能力切成两半），
   被丢弃的小节**点名**，截断处留标记 —— 不许静默（项目纪律：降级要可见）；
3. **不丢键**：只裁内容、不删键（键名本身就是给模型的能力信号）。

裁剪结果同时写进 ``state.metadata["context_budget"]``，便于审计"这次省了多少、
砍了什么"。
"""
from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Optional

# 截断标记：必须出现在给模型的文本里（不许静默截断）。
_TRIM_MARK = " ...[已按上下文预算截断]"

# 永不裁剪的键：缺了模型就写不出 SQL / 算不对口径。
_PROTECTED_KEYS = frozenset({
    "objective", "mode", "analysis_object", "metrics", "dimensions", "filters",
    "time_range", "comparison", "output_format", "constraints", "assumptions",
    "clarification_required", "clarification_questions", "raw",
    "discovered_schema", "sql_dialect", "semantic_constraints", "business_semantics",
    "available_tools", "uploaded_datasets", "data_source_priority", "uploaded_images",
    "previous_attempt", "known_pitfalls", "active_skill_ids", "discovery_summary",
    "method_files_index",
})

# 第三方 MCP 描述的**总**上限（所有外部工具合计）与**单工具**上限。
# 描述是"对方写的"，长度不受控；输入契约（input_schema）保留全文。
MCP_DESC_TOTAL_CHARS = 600
MCP_DESC_PER_TOOL_CHARS = 200

# 辅助信息（可再生、不是回答必需）：优先牺牲。
_AUX_KEYS = (
    "long_term_memory", "known_degradation_risks", "available_tables",
    "handoff_note", "short_term_memory", "conversation_history",
)


def _json_len(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, default=str))


def _split_sections(text: str) -> list[list[str]]:
    """按 Markdown 小节（``### `` 开头）切段，**不切碎小节**。"""
    sections: list[list[str]] = []
    cur: list[str] = []
    for ln in text.split("\n"):
        if ln.startswith("### ") and cur:
            sections.append(cur)
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        sections.append(cur)
    return sections


def _section_title(sec: list[str]) -> str:
    title = next((x[4:].strip() for x in sec if x.startswith("### ")), "")
    return title or "（未命名能力）"


def _trim_sections(
    text: str,
    limit: int,
    *,
    min_keep_sections: int = 0,
) -> tuple[str, int]:
    """按 Markdown 小节裁剪片段，**不切碎小节**。

    小节整体保留（模型看到的是完整的一条能力），放不下的靠后小节整段丢弃，
    并在末尾显式点名丢了什么。不许静默。

    ``min_keep_sections``：**至少**保住几个小节。用于"用户显式勾选的技能"
    —— 它的标题行必须活下来（模型要知道有这项技能），正文可以截断。

    ⚠️ 历史缺陷：原先 ``limit <= 0`` 直接返回空串，等于**整块抹掉**且不留
    任何标记（静默降级）。现在即使全部放不下，也会留下一行"未展开"说明，
    并且键本身保留（键名是给模型的能力信号）。
    """
    if len(text) <= limit and limit > 0:
        return text, 0

    sections = _split_sections(text)
    titles = [_section_title(sec) for sec in sections]

    kept: list[str] = []
    used = 0
    dropped: list[str] = []
    for i, sec in enumerate(sections):
        blob = "\n".join(sec)
        if used + len(blob) + 2 <= limit:
            kept.append(blob)
            used += len(blob) + 2
            continue
        if len(kept) < min_keep_sections:
            # 还没保住 min_keep_sections 个 → 硬截断保住它，**标题行必须完整**
            head = sec[0]
            body = "\n".join(sec[1:])
            room = max(0, limit - used - len(head) - len(_TRIM_MARK) - 3)
            piece = head + ("\n" + body[:room].rstrip() + _TRIM_MARK if body else "")
            kept.append(piece)
            used += len(piece) + 2
            dropped.extend(titles[i + 1:])
        else:
            dropped.extend(titles[i:])
        break

    if dropped:
        kept.append(
            "> 上下文预算不足，以下能力**未展开**：" + "、".join(dropped) + "。"
        )
    new_text = "\n\n".join(kept)
    return new_text, len(text) - len(new_text)


def _trim_mcp_descriptions(tools: Any) -> tuple[Any, int, int]:
    """把外部 MCP 工具的描述压到上限内。返回 ``(tools, 已省字符, 裁了几个)``。

    只裁 ``description``：``name`` 是调用名、``input_schema`` 是参数契约，
    两者都保留（``test_mcp_tool_bridge`` 钉住 planner 必须看见它们）。
    """
    if not isinstance(tools, list) or not tools:
        return tools, 0, 0

    out = []
    saved = 0
    trimmed = 0
    for t in tools:
        if not isinstance(t, dict):
            out.append(t)
            continue
        t = dict(t)
        desc = t.get("description")
        if isinstance(desc, str) and len(desc) > MCP_DESC_PER_TOOL_CHARS:
            t["description"] = desc[:MCP_DESC_PER_TOOL_CHARS].rstrip() + _TRIM_MARK
            saved += len(desc) - len(t["description"])
            trimmed += 1
        out.append(t)

    # 单工具上限仍不够 → 再按总额均摊压一轮
    total_desc = sum(len(t.get("description") or "") for t in out
                     if isinstance(t, dict))
    if total_desc > MCP_DESC_TOTAL_CHARS:
        share = max(40, MCP_DESC_TOTAL_CHARS // max(1, len(out)))
        for t in out:
            if not isinstance(t, dict):
                continue
            desc = t.get("description")
            if isinstance(desc, str) and len(desc) > share:
                new_desc = desc[:share].rstrip() + _TRIM_MARK
                saved += len(desc) - len(new_desc)
                t["description"] = new_desc
    return out, saved, trimmed


def fit_task_context(
    ctx: dict,
    *,
    budget_chars: int,
) -> tuple[dict, list[str]]:
    """把 ``task_context`` 压进**字符**预算 → ``(压后, 说明清单)``。

    ``budget_chars <= 0`` → 不压（保持既有行为）。
    说明清单**必须**由调用方写进 ``state.metadata``（不许静默）。
    """
    if not isinstance(ctx, dict) or budget_chars <= 0:
        return ctx, []
    # ⚠️ 必须 deepcopy：`dict(ctx)` 只是浅拷贝，``out["available_tables"]``
    # 和入参**同一个 list 对象** → 裁剪时 pop 会**改到调用方的数据**
    # （实测：fit 后原 ctx 的 available_tables 少了条目）。
    out = deepcopy(ctx)
    notes: list[str] = []
    before = _json_len(out)

    def _need() -> int:
        return _json_len(out) - budget_chars

    if before <= budget_chars:
        return out, notes

    # ① 第三方 MCP 描述：长度不受我们控制，是本次回归的**直接来源**，先压。
    if "external_tools" in out:
        tools, saved, trimmed = _trim_mcp_descriptions(out.get("external_tools"))
        if saved > 0:
            out["external_tools"] = tools
            notes.append(
                f"外部 MCP 工具描述已压缩（{trimmed} 个工具，共省 {saved} 字符）"
            )
    if _need() <= 0:
        notes.append(f"上下文预算：{before} → {_json_len(out)} 字符")
        return out, notes

    # ② 自动命中的能力详情（披露块）：命中的那个指标模板已在 semantic_constraints
    #    里给了，这里展开的是**其它**候选，信息密度最低 → 整节丢弃。
    for key in ("disclosed_capabilities", "active_skills"):
        val = out.get(key)
        if not isinstance(val, str) or not val:
            continue
        if _need() <= 0:
            break
        # 技能正文是**用户显式勾选**的意图 → 至少保住标题行；
        # 披露块是自动命中的候选 → 可以整节丢弃。
        min_keep = 1 if key == "active_skills" else 0
        new_val, saved = _trim_sections(
            val, max(0, len(val) - _need()), min_keep_sections=min_keep)
        if saved > 0:
            out[key] = new_val
            notes.append(
                f"{key} 已按上下文预算截断（{len(val)} → {len(new_val)} 字符）"
            )

    # ③ 辅助信息（长期记忆 / 可用表 / 降级风险…）：不是回答必需，最后牺牲。
    for key in _AUX_KEYS:
        if _need() <= 0:
            break
        val = out.get(key)
        if val is None:
            continue
        if isinstance(val, str):
            new_val, saved = _trim_sections(val, max(0, len(val) - _need()))
            if saved > 0:
                out[key] = new_val
                notes.append(f"{key} 已按上下文预算截断（省 {saved} 字符）")
        elif isinstance(val, list) and len(val) > 1:
            # 列表：从尾部丢条目（保留键，只是不给那么多条）
            while len(val) > 1 and _need() > 0:
                dropped = val.pop()
                notes.append(
                    f"{key} 末尾条目已丢弃（预算不足）：{str(dropped)[:60]}"
                )

    after = _json_len(out)
    if after > budget_chars:
        notes.append(
            f"上下文预算未完全满足：{after} > {budget_chars} 字符"
            f"（剩余内容为回答所必需，已保留）"
        )
    else:
        notes.append(f"上下文预算：{before} → {after} 字符")
    return out, notes


def apply_to_state(state: Any, notes: list[str], stage: str) -> None:
    """把裁剪说明写进 ``state.metadata``（可观测：降级要可见）。"""
    if not notes:
        return
    meta = getattr(state, "metadata", None)
    if meta is None:
        return
    try:
        meta["context_budget"] = {"stage": stage, "notes": list(notes)}
    except Exception:  # noqa: BLE001 — metadata 写入失败不得打断流水线
        pass


def budget_for(stage: str) -> Optional[int]:
    """从 settings 取该阶段的上下文预算（字符）。"""
    try:
        from ....config import get_settings

        s = get_settings()
        val = getattr(s, "context_budget_chars", 0) or 0
        return int(val) if val > 0 else None
    except Exception:  # noqa: BLE001 — 配置不可读时按"不压"处理
        return None
