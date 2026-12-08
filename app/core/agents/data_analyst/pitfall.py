"""MEM/02：工具级 pitfall 记录 —— 把执行阶段反复踩的坑沉淀到长期记忆。

断在哪：``nodes._persist_lessons`` 已经把 **session 级**教训（execution_failure /
llm_degradation）写回 long_term，但它跑在 Reflection 之后，**只看整轮成败**——
单条工具调用层面的"反复踩同一个坑"（如某张表的列名总写错、某工具总超时）被
淹没在整轮结果里。借鉴 dsh 生态 ``baizhu66018/dsh-pitfall-memory`` 的思路：
**工具失败时立即按 (tool, error_class) 分类记一条 pitfall**，Planner 下轮能看到。

三条纪律（与本仓库其它接入一致）：
- **纯函数**：本模块只做「ToolResult → 记忆条目 dict」，写回走 ``long_term.append``。
- **fail-open**：任何异常都不打断 executor 主路径（``record_tool_failure`` 内 try/except）。
- **开关**：``pitfall_memory_enabled=False``（默认关，避免污染长期记忆；开启后跨
  session 沉淀）。

记忆条目结构（沿用现有 ``type=lesson`` + ``category=tool_pitfall``，scoring.py 已给
``lesson`` 最高重要度 1.0，无需改 scoring）：
``{"type": "lesson", "category": "tool_pitfall", "tool": "...", "error_class": "...",
   "error_sample": "...", "ts": "..."}``。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from ....core.tools.errors import ErrorClass, classify_error

logger = logging.getLogger("da.pitfall")


def build_pitfall(tool: str, error: str | None) -> dict | None:
    """从一次工具失败构造 pitfall 记忆条目；无法分类时返回 None（如空错误）。

    只记错误**类别**（RETRYABLE / NON_RETRYABLE）和一条样本，不堆原始错误串——
    避免长期记忆被同一条 timeout 反复撑爆。
    """
    if not error or not str(error).strip():
        return None
    cls = classify_error(error)
    return {
        "type": "lesson",
        "category": "tool_pitfall",
        "tool": str(tool or ""),
        "error_class": cls.value,
        "error_sample": str(error)[:200],
        "ts": datetime.now(timezone.utc).isoformat(),
    }


def record_tool_failure(tool: str, error: str | None, tenant: str | None = None) -> dict | None:
    """把一次工具失败写入长期记忆。fail-open：异常只 log，不打断 executor。"""
    try:
        from ....config import get_settings
        from ...memory import long_term

        if not getattr(get_settings(), "pitfall_memory_enabled", False):
            return None
        entry = build_pitfall(tool, error)
        if entry is None:
            return None
        long_term.append(entry, tenant=tenant)
        return entry
    except Exception as exc:  # fail-open：pitfall 故障不打断主路径
        logger.warning("pitfall 写回异常（已 fail-open）：%s", exc)
        return None


def recall_pitfalls(tool: str | None = None,
                    limit: int = 5,
                    tenant: str | None = None) -> list[dict]:
    """召回最近的 tool_pitfall 教训，供 Planner/Executor 看见"这个工具最近老出问题"。

    best-effort：读通道故障返回空列表，绝不打断主流水线。
    """
    try:
        from ...memory import long_term

        lessons = long_term.recent_lessons(limit=50, tenant=tenant)
        hits = [l for l in lessons if l.get("category") == "tool_pitfall"]
        if tool:
            hits = [l for l in hits if l.get("tool") == tool]
        return hits[:limit]
    except Exception as exc:  # fail-open
        logger.warning("pitfall 召回异常（已 fail-open）：%s", exc)
        return []
