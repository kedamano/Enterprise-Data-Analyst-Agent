"""LINT/01：报告正文数字 lint —— 定稿前对报告 Markdown 里出现的数字做机械校验。

断在哪：``sources.trace_coverage`` 只回答"findings.evidence 里的数值有没有溯源"，
管不到 Reporter 在正文里"顺手写"的数字。真跑实测过——模型会把证据行 12345.678
四舍五入成 12345.68、把两条查询拼成一个新百分比、甚至凭语感补一个量级，这些都
绕过了现有溯源口径。dsh 生态的 ``zjukop3/dsh-verify-kit``（numberlint）给的是同一
道门：**报告里出现的每个数字都应该能在真实查询结果里找到影子**。

三条纪律（与本仓库其它接入一致）：
- **纯函数**：不花 LLM、不发新查询，只消费 ``state.report`` + ``state.tool_results``。
- **宁缺毋滥**：只挑"像度量的数字"（含小数 / 千分位 / 百分号），纯小整数（步骤号、
  年份、列表序号）不算——避免把"3 个步骤""2024 年"误判成幻觉。
- **fail-open**：任何异常都不打断报告交付；lint 是增益，不是依赖。

返回值挂在 ``state.metadata["report_lint"]``，结构见 :func:`lint_report`。
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger("da.verify_lint")

# 像度量的数字：必须含小数点、千分位或百分号；纯小整数不算。
# 例：命中 12.34 / 1,234 / 56%；不命中 3（步骤号）/ 2024（年份）/ 100（孤立整数）。
_NUM_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\d+\.\d+%?|\d+%", re.IGNORECASE)

# fenced code block / inline code 里的数字不算（SQL 原文、表名、列名都会混进去）
_FENCED_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")

# Markdown 标题 / 列表序号 / 表格对齐分隔行：这些位置的数字是结构，不是度量
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s")
_LIST_INDEX_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{1,}:?\s*\|)+\s*:?-{1,}:?\s*\|?\s*$")


def _strip_code(text: str) -> str:
    """剥掉 fenced / inline code，避免 SQL 原文里的数字被误当度量。"""
    text = _FENCED_RE.sub(" ", text)
    text = _INLINE_CODE_RE.sub(" ", text)
    return text


def _extract_report_numbers(report: str) -> list[str]:
    """提取报告正文里"像度量"的数字字面量（去重，保序）。"""
    out: list[str] = []
    seen: set[str] = set()
    for line in (report or "").splitlines():
        if _HEADING_RE.match(line) or _TABLE_SEP_RE.match(line):
            continue
        # 列表序号本身不算，但序号后的数字仍要扫——去掉序号前缀再匹配
        body = _LIST_INDEX_RE.sub("", line)
        for m in _NUM_RE.finditer(_strip_code(body)):
            tok = m.group(0)
            if tok not in seen:
                seen.add(tok)
                out.append(tok)
    return out


def _collect_evidence_numbers(tool_results: list[Any]) -> list[float]:
    """把 tool_results 的真实返回行（rows / profile）里所有数值收成一维列表。"""
    nums: list[float] = []
    for r in tool_results or []:
        if getattr(r, "status", None) != "SUCCESS":
            continue
        o = getattr(r, "output", None) or {}
        rows = o.get("rows") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            for v in row.values():
                f = _as_float(v)
                if f is not None:
                    nums.append(f)
        profile = o.get("profile")
        if isinstance(profile, dict):
            _collect_from_mapping(profile, nums)
    return nums


def _collect_from_mapping(obj: Any, nums: list[float], depth: int = 0) -> None:
    """递归收集 dict/list 里的数值（profile / 嵌套统计都可能藏数字）。"""
    if depth > 4:
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_from_mapping(v, nums, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _collect_from_mapping(v, nums, depth + 1)
    else:
        f = _as_float(obj)
        if f is not None:
            nums.append(f)


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(",", "").rstrip("%")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _parse_token(token: str) -> tuple[float, bool]:
    """把报告数字字面量解析成 (数值, 是否百分比)。"""
    is_pct = token.endswith("%")
    text = token.rstrip("%").replace(",", "")
    return float(text), is_pct


def _hit(value: float, is_pct: bool, pool: list[float], tolerance: float) -> bool:
    """报告数字能否在证据池里找到影子。

    百分比：容差用绝对值（0.5pp），且不要求证据里真有 56.0 这个数字——
    模型可能从 112/200 现算，这是合法的。
    非百分比：相对容差，默认 0.5%（覆盖四舍五入 / 千分位重排）。

    符号归一（真实基线 q_revenue_diag / q_region_top 的假红）：证据是
    ``-33.04`` / ``-4937060``（下降），报告写成降幅 ``33.0%`` / ``减少 4,937,060``
    （无负号）。方向由上下文词（下降/减少/环比 -x）表达，数值本身一致。
    因此按**绝对值**比较——只放宽正负号，数值仍需对上，真幻觉继续判红。
    """
    if is_pct:
        return any(abs(value - p) <= 0.5 or abs(abs(value) - abs(p)) <= 0.5
                   for p in pool)
    return any(
        abs(value - p) <= tolerance * max(1.0, abs(value), abs(p))
        or abs(abs(value) - abs(p)) <= tolerance * max(1.0, abs(value), abs(p))
        for p in pool
    )


def lint_report(report: str, tool_results: list[Any], tolerance: float = 0.005) -> dict:
    """对报告正文跑 number lint。返回结构化结果，绝不抛异常。

    语义边界：报告里一个"像度量"的数字都没有时 ``rate`` 为 ``None``（未定义），
    **不是 1.0**——把"没测到"报成"全命中"是自欺，与 ``trace_coverage`` 同一纪律。
    """
    try:
        tokens = _extract_report_numbers(report or "")
        if not tokens:
            return {
                "total": 0,
                "hit": 0,
                "rate": None,
                "unmatched": [],
                "note": "报告正文无可校验度量数字",
            }
        pool = _collect_evidence_numbers(tool_results or [])
        unmatched: list[str] = []
        hit = 0
        for tok in tokens:
            value, is_pct = _parse_token(tok)
            if _hit(value, is_pct, pool, tolerance):
                hit += 1
            else:
                unmatched.append(tok)
        rate = round(hit / len(tokens), 4)
        return {
            "total": len(tokens),
            "hit": hit,
            "rate": rate,
            "unmatched": unmatched[:20],
            "low_confidence": rate < 0.5,
        }
    except Exception as exc:  # fail-open：lint 故障不打断报告
        logger.warning("报告数字 lint 异常（已 fail-open）：%s", exc)
        return {"error": str(exc), "rate": None}


def run_lint(state: Any) -> dict | None:
    """从 AgentState 取报告 + 工具结果跑 lint；按配置开关决定是否执行。"""
    try:
        from ....config import get_settings

        settings = get_settings()
        if not getattr(settings, "report_lint_enabled", False):
            return None
        return lint_report(
            getattr(state, "report", "") or "",
            list(getattr(state, "tool_results", None) or []),
            tolerance=float(getattr(settings, "report_lint_tolerance", 0.005)),
        )
    except Exception as exc:
        logger.warning("run_lint 接入异常（fail-open）：%s", exc)
        return None
