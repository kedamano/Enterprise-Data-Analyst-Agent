"""CTX/01：手写 handoff note（结构化交接摘要）。

借鉴 dsh 生态 ``zirscard/dsh-context-extract`` + ``brunhildzhou/dsh-context-zip``：
不靠 LLM 自由摘要压缩，而是按**固定五段结构**（目标 / 已做 / 发现 / 下一步 / 风险）
把"下一步该接着做什么"显式写下来，交给下一轮 Planner，降低 Reflection 阶段
"失忆"（重复已做的步骤、忘掉缺口）的概率。

断在哪：现有 ``_compress_context``（memory/compression.py）是**截断式**压缩——
只保留最近 2 个 tool_result + 压缩 report 历史，它缩小了上下文，但**没有为
"下一步"留下显式交接**。REPLAN 时 Planner 只能从 failed_tools / missing_evidence
零散推断，容易原样重跑旧步骤（这正是 ``previous_attempt.instruction`` 想防的）。

本模块与现有压缩**叠加不替换**：在 ``_compress_context`` 跑完、token 仍偏高的轮次，
额外生成一份 handoff note 注入 Planner，作为"继续做"的显式锚点。

**非破坏性**：不清空/删除任何 state 字段（与 dsh 原版"清空上下文只留 note"不同——
本仓库六节点 pipeline 共享同一 state，清空会破坏 evidence trace 与 Reporter 溯源）。
note 只作为 Planner 的额外提示，主链路读不到它时行为完全不变。

三条纪律（与本仓库其它接入一致）：
- **纯函数**：``build_handoff_note`` 只做「state → dict」，不碰 LLM、不做 I/O。
- **fail-open**：调用方（graph.py）try/except，异常不影响主流水线。
- **开关**：``handoff_compression_enabled=False``（默认关），且仅在
  ``context_compression_enabled=True`` 时生效（handoff 是压缩的补强，不是替代）。
"""
from __future__ import annotations

from typing import Any

# 五段结构：目标 / 已做 / 发现 / 下一步 / 风险（与 dsh-context-extract 对齐）
_SECTIONS = ("目标", "已做", "发现", "下一步", "风险")


def build_handoff_note(state: Any) -> dict[str, Any]:
    """从当前 state 构造五段 handoff note（纯函数）。

    取数全部来自 state 真实字段，缺什么就留空段，**不硬凑**——半成品状态
    也应能生成一份诚实的交接，而不是编造进度。

    返回 ``{"sections": {段名: 正文}, "markdown": 渲染后文本, "replan_round": n}``。
    """
    # 目标：plan.goal，回退 user_query
    goal = ""
    plan = getattr(state, "plan", None)
    if plan is not None:
        goal = (getattr(plan, "goal", "") or "").strip()
    if not goal:
        goal = (getattr(state, "user_query", "") or "").strip()

    # 已做：成功 / 部分成功的工具步骤（按 step 顺序）
    done: list[str] = []
    findings: list[str] = []
    for r in getattr(state, "tool_results", []) or []:
        status = getattr(r, "status", "")
        if status not in ("SUCCESS", "PARTIAL"):
            continue
        step_id = getattr(r, "step_id", "")
        tool = getattr(r, "tool", "")
        done.append(f"{step_id}:{tool}({status})")

    # 发现：analysis.findings 的结论标题（取前若干条，避免 note 膨胀）
    analysis = getattr(state, "analysis", None)
    if analysis is not None:
        for f in (getattr(analysis, "findings", []) or [])[:5]:
            if isinstance(f, dict):
                title = str(f.get("title") or f.get("finding") or f.get("summary") or "").strip()
                if title:
                    findings.append(title)
            elif hasattr(f, "finding"):
                # Finding Pydantic 对象：主字段是 .finding
                title = str(getattr(f, "finding", "") or "").strip()
                if title:
                    findings.append(title)
            elif isinstance(f, str) and f.strip():
                findings.append(f.strip())

    # 下一步 / 风险：优先用 Reflection 的结构化字段（REPLAN 时最有价值）
    next_steps: list[str] = []
    risks: list[str] = []
    reflection = getattr(state, "reflection", None)
    if reflection is not None:
        next_steps = [str(x) for x in (getattr(reflection, "replan_objectives", []) or []) if str(x).strip()]
        # missing_evidence 是"缺什么证据"，本质是下一步要补的
        missing = [str(x) for x in (getattr(reflection, "missing_evidence", []) or []) if str(x).strip()]
        next_steps.extend(missing)
        risks = [str(x) for x in (getattr(getattr(reflection, "raw", None) or {}, "risk_points", []) or []) if str(x).strip()]
    # 回退：plan.risk_points
    if not risks and plan is not None:
        risks = [str(x) for x in (getattr(plan, "risk_points", []) or []) if str(x).strip()]

    sections = {
        "目标": goal,
        "已做": "\n".join(f"- {d}" for d in done),
        "发现": "\n".join(f"- {x}" for x in findings),
        "下一步": "\n".join(f"- {x}" for x in next_steps),
        "风险": "\n".join(f"- {x}" for x in risks),
    }
    markdown = render_handoff_block(sections)
    return {
        "sections": sections,
        "markdown": markdown,
        "replan_round": getattr(state, "replan_count", 0),
    }


def render_handoff_block(sections: dict[str, str]) -> str:
    """把五段渲染成一段 Markdown（纯函数）。

    空段跳过，避免"目标：（空）"这种噪音；全空时返回空串。
    """
    parts: list[str] = ["## Handoff Note（结构化交接）"]
    for name in _SECTIONS:
        body = (sections.get(name) or "").strip()
        if not body:
            continue
        parts.append(f"**{name}**\n{body}")
    if len(parts) == 1:
        return ""
    return "\n\n".join(parts)
