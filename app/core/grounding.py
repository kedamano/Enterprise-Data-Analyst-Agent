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

# 数值扫描规则：可选符号 + 千分位 + 小数 + 科学计数法。
#
# **必须带符号**：此前 ``\d[\d,]*\.?\d*`` 不含符号，``step_value_index`` 把工具输出里
# 所有负数都存成正数，于是报告写的 ``-33.88`` 永远匹配不到 ``-33.88``（只能靠同步骤
# 减法偶然蒙对）。负号只吃**独立出现**的（前面不是数字/小数点/逗号），否则
# ``2024-11`` 的月份尾巴会被当成 ``-11``，``1-2`` 会被读成 ``1`` 和 ``-2``。
_NUMBER_RE = re.compile(
    r"(?<![\d.,])[-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?"
)

# 复合数值的 token 规则：可选符号 + 千分位 + 小数。负号只吃**独立出现**的
# （前面不是数字/小数点/逗号），否则 "2024-11" 的月份尾巴会被当成 -11。
_NUMERIC_TOKEN_RE = re.compile(r"(?<![\d.,])[-+]?\d[\d,]*(?:\.\d+)?")
_SCI_RE = re.compile(r"[-+]?\d+(?:\.\d+)?[eE][-+]?\d+")

# 时间标签不是数值主张：报告里几乎每份都有日期/月份/年份，不先剥离，
# "2024-11: 294,000" 会被拆成 2024 / 11 / 294,000 三个 claim，分母被系统性虚增。
# 顺序敏感：先吃掉"年-月"完整日期，再吃孤立的"月""年"。
_PERIOD_RE = re.compile(
    r"\d{4}\s*[-/年]\s*\d{1,2}\s*(?:月|日|[-/]\d{1,2}\s*日?)?"
    r"|\d{1,2}\s*月\s*"
    r"|\d{4}\s*年\s*"
)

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
    """文本里的数值字面量（保序、含千分位、**保留符号**）。

    符号保留是 I/O 实测暴露的口径缺陷：工具输出 ``{"change_pct": -33.04}`` 序列化成
    ``-33.04``，扫描规则不含负号时 ``step_value_index`` 存进去的是 ``33.04``，报告正文
    的 ``-33.04`` 直接匹配永远失败。保留符号后 ``2024-11`` 仍拆成 ``2024`` / ``11``
    （lookbehind 挡住负号），不会引入日期噪声。
    """
    return _NUMBER_RE.findall(text or "")


def as_float(token: str) -> float | None:
    """把带千分位的数字字面量转成 float；转不了返回 None。"""
    try:
        return float(str(token).replace(",", ""))
    except (TypeError, ValueError):
        return None


def numeric_constituents(value: Any) -> list[float]:
    """把一个 evidence 取值拆成它主张的**数值 constituent**列表。

    为什么需要它（I/O 实测暴露的口径盲区）：``sources.trace_coverage`` 此前只认
    ``float(value)`` 能**整体**解析的单一数值。真实 Analyst 产物里大量 evidence 是
    复合串——``"10,828,418.42 vs 16,171,021.74，差额=-5,342,603.32"``、
    ``"volume_effect≈-405,544；price_effect≈-5,064,100"``——``float()`` 一律失败，
    **整条 evidence 被跳过**：一次完整分析跑下来 ``numeric_claims=0``、覆盖率恒
    ``None``，指标对最该被看见的部分完全失明。

    每个 constituent 都是一条**独立**数值主张（表里的一行、一项对比、一个占比），
    所以按 constituent 计数，而不是按 evidence 计数——把"一个 evidence 塞了 6 个
    数字"和"只塞了 1 个"在分母上区分开。

    剥离规则（有界、可审计，不退化成"任意文本里的数字都算 claim"）：

    1. **时间标签先剥**（``2024-11`` / ``7月`` / ``2024 年``）——日期不是业务量主张，
       否则分母被系统性虚增；
    2. 科学计数法整体作为一个 constituent（``1.2e8`` ≠ ``1.2`` + ``8``）；
    3. 剩余数值字面量按 ``_NUMERIC_TOKEN_RE`` 提取，保留符号与千分位。

    返回**空列表**表示"这个取值不主张任何数值"（解读/建议文本）。
    """
    if value is None or isinstance(value, bool):
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    if not isinstance(value, str):
        return []
    text = value.strip()
    if not text:
        return []

    # 整体就是一个数值（含 "1.2e8"、"-35.61"、"1,245"）→ 单一 constituent
    bare = _SCI_RE.fullmatch(text) or _NUMERIC_TOKEN_RE.fullmatch(text)
    if bare:
        n = as_float(text.replace(" ", ""))
        return [n] if n is not None else []

    stripped = _PERIOD_RE.sub(" ", text)
    out: list[float] = []
    for token in _SCI_RE.findall(stripped):
        n = as_float(token.replace(" ", ""))
        if n is not None:
            out.append(n)
    for token in _NUMERIC_TOKEN_RE.findall(_SCI_RE.sub(" ", stripped)):
        n = as_float(token)
        if n is not None:
            out.append(n)
    return out


def claims_of_value(value: Any) -> int:
    """一个 evidence 取值主张的数值 claim 条数（``0`` = 非数值主张）。"""
    return len(numeric_constituents(value))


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
