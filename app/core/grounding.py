"""数值出处（grounding）纯函数 —— gate 与 eval 复核端**共享的唯一口径**。

抽出动机：acceptance_gate 的 strict 逐字引用门与 eval 的 ``acceptance_gate_recheck``
必须用**同一套**数值 token / 容差判定，否则"gate 说没出处、复核说有"会各执一词
（与 ``sources.trace_coverage`` 强调的"唯一口径"同一纪律）。这里只放零依赖纯函数，
不 import config / llm / runner，供两侧安全复用。
"""
from __future__ import annotations

import json
import re
from typing import Any

_NUMBER_RE = re.compile(r"\d[\d,]*\.?\d*")

# 常见单位换算倍率（报告值 × 倍率 = 原始 SQL 输出值）。
# 万 → ×10000；亿 → ×100000000；百分比 → ×100（比率→百分数）。
# 只列常见倍率，不穷举——避免退化成"任意乘除都算有出处"。
_UNIT_FACTORS = (10_000.0, 100_000_000.0, 100.0)


def unit_conversions(value: float) -> list[float]:
    """一个数值的**常见单位换算呈现**集合。

    SQL 返回全量数（如 ``11547661.58``），报告常写换算值（如 ``1,154.8 万``
    = 11548000）。把 ``value ÷ 常见倍率`` 的派生值一并纳入 ground 集合，
    报告正文 grounding 才判得到"万/亿/百分比"写法。

    与 :func:`value_in_step` 的单位换算层**同一组倍率**（``_UNIT_FACTORS``），
    保持 gate 与 eval 复核端"唯一口径"。
    """
    out: list[float] = []
    for factor in _UNIT_FACTORS:
        if abs(value) >= factor:  # 小于倍率的不产生换算（避免噪声小数）
            out.append(value / factor)
    return out


def number_tokens(text: str) -> list[str]:
    """文本里的数值字面量（保序、含千分位）。"""
    return _NUMBER_RE.findall(text or "")


def as_float(token: str) -> float | None:
    """把带千分位的数字字面量转成 float；转不了返回 None。"""
    try:
        return float(str(token).replace(",", ""))
    except (TypeError, ValueError):
        return None


def step_value_index(tool_results: list[Any]) -> dict[str, list[float]]:
    """按 step_id 建立**成功**工具结果的数值出处索引。

    只认 ``status == SUCCESS``（失败结果的 output 不是证据——否则一条报错查询
    会成为编造数字的挡箭牌）。返回 ``{step_id: [数值...]}``。
    """
    by_step: dict[str, list[float]] = {}
    for r in (tool_results or []):
        if getattr(r, "status", "") != "SUCCESS":
            continue
        blob = json.dumps(getattr(r, "output", None) or {}, ensure_ascii=False, default=str)
        nums = [v for v in (as_float(t) for t in number_tokens(blob)) if v is not None]
        sid = str(getattr(r, "step_id", "") or "")
        if sid:
            by_step.setdefault(sid, []).extend(nums)
    return by_step


def value_in_step(value: Any, sql_id: str, by_step: dict[str, list[float]]) -> bool:
    """strict 数值出处判定：value 是否出现在它声称的 sql_id 输出里。

    三层匹配，逐层放宽——gate 可以据此收紧，但不会无边界地放宽：

    1. **直接匹配**：``max(1e-6, 1% * |v|)`` 容差，吸收四舍五入差异。
    2. **单位换算**：``v × 常见倍率`` 出现在步骤值里 → 有出处。
       典型：SQL 返回 ``11548000``，报告写 ``1,154.8 万``（× 10000）。
    3. **同步骤减法**：``v = a - b``（a, b ∈ 同一步骤输出）→ 有出处。
       典型：SQL 返回 ``35078`` 和 ``32962``，结论写 ``环比 +2116``。

    纪律：减法限定**同一步骤**（跨步骤算术可拼凑任意数）且步骤值数
    ``≤ 50``（防大表 O(n²)）；单位换算限定 3 个常见倍率。编造数字
    （随机值、跨步骤拼凑）仍然判不出处。
    """
    v = as_float(str(value if value is not None else ""))
    if v is None:
        return False
    sid = str(sql_id or "")
    if not sid or sid not in by_step:
        return False
    values = by_step[sid]

    # 1. 直接匹配
    if any(abs(t - v) <= max(1e-6, 0.01 * abs(v)) for t in values):
        return True

    # 2. 单位换算：报告用万/亿/百分比，原始 SQL 是全量数
    for factor in _UNIT_FACTORS:
        scaled = v * factor
        if any(abs(t - scaled) <= max(1e-6, 0.01 * abs(scaled)) for t in values):
            return True

    # 3. 同步骤减法：v = a - b → b = a - v，检查 b 是否也在步骤值里
    #    容差由 **目标派生值 v 的精度**决定（0.01×|v|），不基于 |b|——否则
    #    b≈a 都是大数时容差会吞掉 v 本身（1%×大数 ≫ v）。
    #    限定步骤值数 ≤ 50：真实 SQL 返回超过 50 行时不做 pairwise，防 O(n²)
    v_tol = max(1e-6, 0.01 * abs(v))
    if 2 <= len(values) <= 50:
        for a in values:
            b = a - v
            if abs(b) < 1e-9:
                continue
            if any(abs(t - b) <= v_tol for t in values):
                return True

    return False


def value_match_kind(value: Any, sql_id: str,
                     by_step: dict[str, list[float]]) -> str | None:
    """诊断辅助：返回 value 的出处匹配方式，供审计日志使用。

    返回 ``"direct"`` / ``"unit_conversion"`` / ``"same_step_diff"`` 或
    ``None``（无出处）。gate 的 ``unresolved[].reason`` 可以用它区分
    "真编造"和"识别到派生"——让收紧阈值时有更细粒度的误报分析依据。
    """
    v = as_float(str(value if value is not None else ""))
    if v is None:
        return None
    sid = str(sql_id or "")
    if not sid or sid not in by_step:
        return None
    values = by_step[sid]

    if any(abs(t - v) <= max(1e-6, 0.01 * abs(v)) for t in values):
        return "direct"
    for factor in _UNIT_FACTORS:
        scaled = v * factor
        if any(abs(t - scaled) <= max(1e-6, 0.01 * abs(scaled)) for t in values):
            return "unit_conversion"
    v_tol = max(1e-6, 0.01 * abs(v))
    if 2 <= len(values) <= 50:
        for a in values:
            b = a - v
            if abs(b) < 1e-9:
                continue
            if any(abs(t - b) <= v_tol for t in values):
                return "same_step_diff"
    return None
