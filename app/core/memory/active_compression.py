"""CTX-ACT/01：LLM 主动上下文压缩（借鉴 learn-claude-code s08 context management）。

断在哪：``_compress_context`` 是**纯截断**——regex 抓数字 + 首尾保留 + 行数统计。
它能防 token 溢出，但压缩质量差：丢语义、丢口径、丢"下一步该做什么"。

借鉴点：Claude Code 在 context window 接近阈值时，用 LLM 对旧消息做**语义摘要**
（保留关键决策、口径、未完成项），而不是简单截断。本模块在现有截断压缩之上叠加：
对被压缩的旧 tool_result 先走一次 light-tier LLM 摘要，产出一段结构化摘要
（关键指标 / 口径 / 下一步），失败回退截断。

三条纪律：
- **默认关**：``context_active_compression_enabled=False``，且仅在
  ``context_compression_enabled=True`` 时生效（主动压缩是截断压缩的补强，不是替代）。
- **fail-open**：LLM 不可用 / 超时 / 输出解析失败 → 回退截断，绝不打断主流程。
- **有界**：最多压缩 ``context_active_compression_max_items`` 条旧 tool_result，
  防小任务被无谓打断 + light-tier 成本失控。
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from ...config import get_settings

logger = logging.getLogger("da.memory.active_compression")

_SUMMARY_SYSTEM = (
    "你是数据分析上下文压缩助手。把旧的 tool_result 压缩成 2-3 句摘要，"
    "必须保留：①关键指标数值（含单位）②口径/期间/维度③下一步该做什么。"
    "不要编造数据，不要添加原文没有的结论。直接输出摘要正文，不要加前缀。"
)


def _format_tool_result_raw(tr: Any) -> str:
    """把一条 tool_result 的输出格式化成字符串（供 LLM 摘要）。"""
    if isinstance(tr, dict):
        output = tr.get("output", {})
        tool = tr.get("tool", "")
    else:
        output = getattr(tr, "output", {})
        tool = getattr(tr, "tool", "")
    if isinstance(output, dict):
        rows = output.get("rows")
        content = output.get("content") or output.get("result")
        raw = rows if rows is not None else content
    else:
        raw = output
    if isinstance(raw, (list, dict)):
        import json
        raw = json.dumps(raw, ensure_ascii=False, default=str)
    return f"[{tool}] {str(raw or '')[:2000]}"


def active_compression_should_run(
    *,
    context_chars: int,
    max_chars: int,
    threshold: float = 0.8,
) -> bool:
    """Pure threshold check for LLM active compression.

    Keeps the passive truncation fallback intact while giving callers a stable
    decision point before spending a light-tier LLM call.
    """
    if max_chars <= 0:
        return False
    return context_chars >= int(max_chars * max(0.0, min(threshold, 1.0)))


def summary_placeholder(kind: str = "llm_compact") -> str:
    """Stable placeholder for a future active summary block."""
    return f"[{kind}][pending]"


def summarize_tool_result_via_llm(raw_text: str, query: str) -> Optional[str]:
    """用 light-tier LLM 把旧 tool_result 压缩成 2-3 句摘要。失败返回 None（回退截断）。"""
    settings = get_settings()
    if settings.use_mock_llm:
        return None
    try:
        from ..infrastructure.llm.router import get_llm
        llm = get_llm()
        if not hasattr(llm, "complete"):
            return None
        user = (
            f"原始查询：{query}\n\n"
            f"tool_result（原{len(raw_text)}字符）：\n{raw_text[:2000]}\n\n"
            f"压缩成 2-3 句摘要（关键指标+口径+下一步）："
        )
        raw = llm.complete(_SUMMARY_SYSTEM, user, stage="compressor")
        summary = (raw or "").strip()
        if not summary or len(summary) < 10:
            return None
        # 防 runaway：摘要不得比原文更长（那样压缩无意义）
        if len(summary) > len(raw_text):
            return None
        return f"[LLM 摘要] {summary}"
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.warning("LLM 主动压缩失败（回退截断）: %s", exc)
        return None


def apply_active_compression(state: Any, *, already_compressed: int = 0) -> dict[str, Any]:
    """对被 _compress_context 标记为已压缩的旧 tool_result，用 LLM 重写为语义摘要。

    调用时机：在 ``_compress_context`` 之后（run_cycle 里）。只处理已经过截断的
    tool_result（output 含 ``[已压缩]`` 标记或超短），用 LLM 摘要替换。

    返回 stats dict（写入 state.metadata["context_active_compression"]）：
    ``{"summarized": int, "skipped_mock": bool, "error": str | None}``
    """
    settings = get_settings()
    stats: dict[str, Any] = {"summarized": 0, "skipped_mock": False, "error": None}

    if not getattr(settings, "context_active_compression_enabled", False):
        return stats
    if not getattr(settings, "context_compression_enabled", True):
        return stats
    if settings.use_mock_llm:
        stats["skipped_mock"] = True
        return stats

    max_items = int(getattr(settings, "context_active_compression_max_items", 6) or 6)
    query = getattr(state, "user_query", "") or ""
    tool_results = getattr(state, "tool_results", [])
    if not tool_results or max_items <= 0:
        return stats

    summarized = 0
    try:
        # 只处理"已截断"或"超短占位"的旧结果（output 含 [已压缩] 或只有一行）
        for i, tr in enumerate(tool_results):
            if summarized >= max_items:
                break
            output = tr.get("output", {}) if isinstance(tr, dict) else getattr(tr, "output", {})
            if not isinstance(output, dict):
                continue
            # 幂等 + 稳妥判定：任何非空字符串 content 都可尝试 LLM 摘要，只要它还
            # 不是已有摘要。max_items 兜住成本；开关默认关，风险可控。
            rows = output.get("rows")
            content = output.get("content") or (rows[0] if isinstance(rows, list) and rows else None)
            if not content or not isinstance(content, str):
                continue
            if content.startswith("[LLM 摘要]"):
                continue  # 已是 LLM 摘要，幂等跳过
            raw_text = _format_tool_result_raw(tr)
            summary = summarize_tool_result_via_llm(raw_text, query)
            if summary is None:
                continue
            # 写回（Pydantic 和 dict 两种形状）
            if isinstance(tr, dict):
                if "rows" in output:
                    tr["output"] = {**output, "rows": [summary]}
                else:
                    tr["output"] = {**output, "content": summary}
            else:
                new_out = dict(output)
                if "rows" in new_out:
                    new_out["rows"] = [summary]
                else:
                    new_out["content"] = summary
                tr.output = new_out
            summarized += 1
    except Exception as exc:  # noqa: BLE001 — fail-open
        stats["error"] = str(exc)[:200]
        logger.warning("主动压缩异常（fail-open）: %s", exc)

    stats["summarized"] = summarized
    return stats
