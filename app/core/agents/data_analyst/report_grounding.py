"""GROUND/01：报告正文大额数值溯源护栏（生产侧）。

断在哪：eval 的 `ungrounded_numbers` 能抓出报告正文里在全部工具结果/证据中
都找不到出处的大额数值，但生产侧 Reporter 定稿前只跑 `verify_lint`（只覆盖
"像度量"的数字且仅打 warning），无源大额数字仍会原样交付给用户。

这里复用 `app.core.grounding.ungrounded_numbers`（与 eval 同一口径）：
- 命中无源大额数字 → 替换为 `[数值待核实]`，并在报告顶部显式披露；
- 原始命中清单/替换次数写入 `metadata["report_grounding"]` 与 warnings；
- 任何异常 fail-open，绝不打断报告交付。
"""
from __future__ import annotations

import logging
import re
from typing import Any

from ....core.grounding import replace_number_tokens, ungrounded_numbers

logger = logging.getLogger("da.report_grounding")

PLACEHOLDER = "[数值待核实]"


def render_grounding_block() -> str:
    """无源大额数字的显式披露块（不含数字，避免披露本身再被当成无源数值）。"""
    return (
        "> **数据核验提示**：报告中有大额数值无法在查询结果或证据中找到出处，"
        f"已标记为 `{PLACEHOLDER}`，请勿直接引用；原始命中清单见运行元数据。"
    )


def _insert_after_h1(report: str, block: str) -> str:
    m = re.match(r"\A(#[^\n]*\n+)", report)
    if m:
        return report[:m.end()] + block + "\n\n" + report[m.end():]
    return block + "\n\n" + report


def apply_report_grounding_guard(state: Any) -> dict[str, Any] | None:
    """对定稿报告执行无源大额数值拦截；返回结果字典，异常/关闭返回 None。"""
    try:
        from ....config import get_settings

        settings = get_settings()
        if not getattr(settings, "report_grounding_guard_enabled", True):
            return None
        report = getattr(state, "report", "") or ""
        if not isinstance(report, str) or not report.strip():
            return None
        findings = getattr(getattr(state, "analysis", None), "findings", None) or []
        min_abs = float(getattr(settings, "report_grounding_min_abs", 1000.0) or 1000.0)
        bad = ungrounded_numbers(
            report,
            list(getattr(state, "tool_results", None) or []),
            findings,
            min_abs=min_abs,
        )
        result: dict[str, Any] = {
            "ungrounded_numbers": bad,
            "replaced": 0,
            "placeholder": PLACEHOLDER,
        }
        if bad:
            repaired, replaced = replace_number_tokens(report, bad, PLACEHOLDER)
            if replaced:
                state.report = _insert_after_h1(repaired, render_grounding_block())
                result["replaced"] = replaced
                state.metadata.setdefault("warnings", []).append(
                    f"报告正文有 {len(bad)} 个大额数值无出处，已标记为 {PLACEHOLDER}："
                    f"{bad[:5]}"
                )
                logger.warning(
                    "报告正文无源大额数值已标记：%d 个 token / %d 处",
                    len(bad), replaced,
                )
        state.metadata["report_grounding"] = result
        return result
    except Exception as exc:  # noqa: BLE001 — 护栏故障不打断报告交付
        logger.warning("报告数值溯源护栏异常（fail-open）: %s", exc)
        try:
            state.metadata["report_grounding_error"] = str(exc)[:300]
        except Exception:
            pass
        return None
