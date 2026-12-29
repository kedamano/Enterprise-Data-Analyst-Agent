"""数值出处（grounding）纯函数 —— gate 与 eval 复核端**共享的唯一口径**。

抽出动机：acceptance_gate 的 strict 逐字引用门与 eval 的 ``acceptance_gate_recheck``
必须用**同一套**数值 token / 容差判定，否则"gate 说没出处、复核说有"会各执一词
（与 ``sources.trace_coverage`` 强调的"唯一口径"同一纪律）。这里只放零依赖纯函数，
不 import config / llm / runner，供两侧安全复用。
"""
from __future__ import annotations

import bisect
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

# 单位换算的取整容差：报告写「1,315 万元」而原始 SQL 是 13,154,801.37 时，
# 换算后 1315.48 与 1315 的 1% 相对容差（13.15）够用；但「1,220 万元」
# （来自 19,636,097.81 ÷ 450 × 71 之类派生）这类写法常只保留到万位整数，
# 差额换算后的小数部分（0.4~0.6）在**小数位取整**上仍是合法呈现。
# 只允许**至多 0.5 个原始单位（万/亿）的取整误差**，不做任意放宽：
# 编造的数（差几个百分点）仍然判不出处。
_UNIT_ROUND_TOL = 0.5

# 同步骤减法派生只对"中等规模"步骤做 pairwise（O(n²)），保持有界。
# 真实基线 q_region_top 的 loop_s8 有 75 个数值 token，原上限 50 把它整段
# 跳过，于是 16171021.74 - 10828418.42 被误判"无出处"。上限放宽到 200，
# 最坏 200²=4 万次比较仍可接受；更大的表不做，避免慢查询。
def _same_step_diff(values: list[float], v: float) -> bool:
    """同步骤减法判定：步骤值里是否存在 ``a`` 使 ``a - v`` 也在步骤值里。

    复杂度 **O(n log n)**（排序一次 + 每个 a 二分），替代 O(n²) 两两配对，
    所以不再需要"步骤值太多就整个跳过"的上限——真实 SQL 返回几百上千个
    数值时，同一步内的合法派生（环比差额、上下半年差额）照样判有出处。
    跨步骤拼凑仍判无出处：只在本步骤的 values 内部找 b。
    """
    if len(values) < 2:
        return False
    tol = max(1e-6, 0.01 * abs(v))
    ordered = sorted(values)
    for a in values:
        b = a - v
        if abs(b) < 1e-9:
            continue
        i = bisect.bisect_left(ordered, b - tol)
        if i < len(ordered) and abs(ordered[i] - b) <= tol:
            return True
    return False


def _same_step_sum(values: list[float], v: float) -> bool:
    """同步骤加法判定：步骤值里是否存在 ``a, b`` 使 ``a + b = v``。

    与 :func:`_same_step_diff` 对称，覆盖"合计/后缀和"派生（真实基线 q_category_orders：
    ``88,266 + 84,084 = 172,350``、``36,166,892.24 + 36,351,402.91 = 72,518,295.15``）。
    复杂度同样 **O(n log n)**（排序一次 + 每个 a 二分），任意规模不丢判定。
    只认**同一步骤**——跨步骤加法可拼凑任意数，不放大。
    """
    if len(values) < 2:
        return False
    tol = max(1e-6, 0.01 * abs(v))
    ordered = sorted(values)
    for a in values:
        b = v - a
        if abs(b) < 1e-9:
            continue
        i = bisect.bisect_left(ordered, b - tol)
        if i < len(ordered) and abs(ordered[i] - b) <= tol:
            return True
    return False


def _same_step_ratio(values: list[float], v: float) -> bool:
    """同步骤比例派生判定：``v = a / b * 100``（a, b ∈ 同一步骤输出）。

    真实基线 q_category_orders 的合法占比：``187 / 780 × 100 = 23.97``、
    ``36,127,986.66 / 144,857,578.40 × 100 = 24.94``。分子/分母都在同一步骤
    （分母可能是该列跨行合计，由 :func:`step_value_index` 的后缀和补充），
    只有百分数本身是 Analyst 的除法结论。

    有界约束（缺一不放行，防退化成"任意除法都算有出处"）：

    - ``0 < |v| < 1000``：只认**百分数量级**；倍率（如 1,154.8 万 = ×10000）
      是单位换算，走 :func:`_unit_scaled_in_values`，不在这里放大。
    - ``v`` 至多两位小数：真实占比都是百分数保留 1~2 位（``23.97``），
      任意四位小数（``1.2345``）可被密网格巧合导出，不放行。
    - ``a, b > 0`` 且 ``b > a * 1.01``：分子分母为正、分母更大且占比 < 99%。
    - 容差 **绝对 0.005**：真实占比保留 1~2 位小数（``23.97``），
      半位即够。不基于 v 或 b 的相对容差——否则密网格（``i×7.13``）
      能在 1% 内凑出任意百分数（``71.3/206.77×100=34.48≈34.3``）。
    - **分母必须是步骤值的前 3 大**：占比的分母几乎总是该列合计/基准
      （``780``、``144857578.40``），是步骤里的最大值或次大值。密网格
      巧合（``206.77`` 不是前 3 大）被排除——否则任意两值相除都能凑出
      某百分比。

    复杂度 **O(n log n)**（排序一次 + 每个 a 二分），任意规模有界。
    跨步骤比例不认：``a`` 在本步骤、``b`` 在别的步骤无法拼凑验证。
    """
    if not (0 < abs(v) < 1000):
        return False
    if abs(v - round(v, 2)) > 1e-9:
        return False
    if len(values) < 2:
        return False
    ordered = sorted(values)
    top = ordered[-3:]
    for a in values:
        if a <= 0:
            continue
        # 目标分母：b ≈ a × 100 / v。只找 ordered 里最接近 target_b 的值，
        # 再回验 ``a / b × 100`` 与 v 的**绝对差**（基于 v 的容差）。
        target_b = a * 100.0 / v
        if target_b <= 0 or not (target_b > a * 1.01):
            continue
        i = bisect.bisect_left(ordered, target_b)
        for b in (ordered[i - 1:i + 2] if 0 < i < len(ordered)
                  else ordered[max(0, i - 1):min(len(ordered), i + 2)]):
            if b <= 0 or b <= a * 1.01:
                continue
            if b not in top:
                continue
            ratio = a / b * 100.0
            if abs(ratio - v) <= 5e-3:
                return True
    return False


def _unit_scaled_in_values(v: float, values: list[float]) -> bool:
    """``v`` 是否等于某个步骤值的单位换算呈现（允许至多 0.5 个单位取整误差）。

    百分比（×100）不做取整容差——百分数常带 1~2 位小数，取整误差会放大成
    0.5pp，足以把编造的百分比判成有出处。

    同时支持**反方向**（``v ÷ factor``）：报告写 ``23.97``，步骤存 ``0.2397``
    （= 23.97 ÷ 100）。只对 ×100 做反方向，避免任意除退化。

    正向换算加**量级门槛**：报告写「X 万」时 X 至少是百万级（``X >= 100``），
    写「X 亿」时 X 至少是亿级（``X >= 1``）。否则极小报告值（``1.2345``）乘
    大倍率后落在大数网格附近，1% 容差会把它兜成"有出处"——编造小数借
    ×10000 换算命中相近后缀和（真实回归：``1.2345 × 10000 = 12345`` 命中
    ``12342.03`` 后缀和）。牺牲「1.2 万」这类罕见写法，换取编造值不放行。
    """
    for factor in _UNIT_FACTORS:
        if factor in (10_000.0, 100_000_000.0):
            # 量级门槛：报告值本身须是「万/亿」合理量级（见函数说明）。
            if abs(v) < (100.0 if factor == 10_000.0 else 1.0):
                continue
        # 正向：报告值 × 倍率 = 原始步骤值（如 1154.8 万 × 10000 = 11548000）
        scaled = v * factor
        tol = max(1e-6, 0.01 * abs(v)) * factor
        if factor in (10_000.0, 100_000_000.0):
            tol = max(tol, _UNIT_ROUND_TOL * factor)
        if any(abs(t - scaled) <= tol for t in values):
            return True
        # 反方向：报告值 ÷ 倍率 = 原始步骤值（如 23.97 ÷ 100 = 0.2397）
        if factor == 100.0:
            unscaled = v / factor
            tol = max(1e-6, 0.01 * abs(unscaled))
            if any(abs(t - unscaled) <= tol for t in values):
                return True
    return False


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

    除输出本身的数值外，**结构化 SQL 输出**（``output.rows`` 是 dict 列表）
    额外补充每列**跨行后缀和**（末 k 行合计）。真实基线 q_category_orders：
    ``144,857,578.40 = 72,518,295.15 + 36,127,986.66 + 36,211,296.59`` 是合法
    合计，但不在任何单行输出里——不补则同步骤比例/加法判不到它。
    有界：行数 ≤ 2000、列数 ≤ 64，只做后缀和（不做任意子集和，防组合爆炸）。
    """
    by_step: dict[str, list[float]] = {}
    for r in (tool_results or []):
        if getattr(r, "status", "") != "SUCCESS":
            continue
        output = getattr(r, "output", None) or {}
        blob = json.dumps(output, ensure_ascii=False, default=str)
        nums = [v for v in (as_float(t) for t in number_tokens(blob)) if v is not None]
        sid = str(getattr(r, "step_id", "") or "")
        if sid:
            by_step.setdefault(sid, []).extend(nums)
            by_step[sid].extend(_row_suffix_totals(output))
    return by_step


def _row_suffix_totals(output: Any) -> list[float]:
    """结构化 SQL 输出的每列跨行后缀和（有界，见 :func:`step_value_index`）。"""
    if not isinstance(output, dict):
        return []
    rows = output.get("rows")
    if not isinstance(rows, list) or not (1 <= len(rows) <= 2000):
        return []
    if not all(isinstance(row, dict) for row in rows):
        return []
    columns = [k for k, v in rows[0].items()
               if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not (1 <= len(columns) <= 64):
        return []
    out: list[float] = []
    for col in columns:
        running = 0.0
        for row in reversed(rows):
            v = row.get(col)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            running += float(v)
            out.append(running)
    return out


def value_in_step(value: Any, sql_id: str, by_step: dict[str, list[float]]) -> bool:
    """strict 数值出处判定：value 是否出现在它声称的 sql_id 输出里。

    五层匹配，逐层放宽——gate 可以据此收紧，但不会无边界地放宽：

    1. **直接匹配**：``max(1e-6, 1% * |v|)`` 容差，吸收四舍五入差异。
    2. **单位换算**：``v × 常见倍率`` 出现在步骤值里 → 有出处。
       典型：SQL 返回 ``11548000``，报告写 ``1,154.8 万``（× 10000）。
    3. **同步骤减法**：``v = a - b``（a, b ∈ 同一步骤输出）→ 有出处。
       典型：SQL 返回 ``35078`` 和 ``32962``，结论写 ``环比 +2116``。
    4. **同步骤加法**：``v = a + b``（a, b ∈ 同一步骤输出）→ 有出处。
       典型：``88,266 + 84,084 = 172,350``（合计/后缀和）。
    5. **同步骤比例**：``v = a / b × 100``（a, b ∈ 同一步骤输出）→ 有出处。
       典型：``187 / 780 × 100 = 23.97``（产品占比）。
    6. **任意成功步骤兜底**：值在**任一其它成功步骤**直接存在/单位换算命中，
       算"有出处但引用错步骤"（合法引用错误），不放行任意加减。

    纪律：加减法限定**同一步骤**（跨步骤算术可拼凑任意数）；用排序 + 二分做有界
    查找，任意规模都不丢判定；单位换算限定 3 个常见倍率；兜底只放行直接/换算。
    编造数字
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
    if _unit_scaled_in_values(v, values):
        return True

    # 3. 同步骤减法：v = a - b → b = a - v，检查 b 是否也在步骤值里。
    #    容差由 **目标派生值 v 的精度**决定（0.01×|v|），不基于 |b|——否则
    #    b≈a 都是大数时容差会吞掉 v 本身（1%×大数 ≫ v）。
    #    有界查找（排序 + 二分）：不再因步骤值多而整步跳过减法判定。
    if _same_step_diff(values, v):
        return True

    # 4. 同步骤加法：v = a + b → b = v - a，检查 b 是否也在步骤值里。
    if _same_step_sum(values, v):
        return True

    # 5. 同步骤比例：v = a / b × 100（有界，防任意除法）。
    if _same_step_ratio(values, v):
        return True

    # 6. 任意成功步骤兜底：值在其它成功步骤里直接存在/单位换算命中。
    #    这是最宽的一层，只放行"真值已在别处"，不放行任意加减。
    if _value_in_any_other_step(v, sid, by_step):
        return True

    return False


def value_match_kind(value: Any, sql_id: str,
                     by_step: dict[str, list[float]]) -> str | None:
    """诊断辅助：返回 value 的出处匹配方式，供审计日志使用。

    返回 ``"direct"`` / ``"unit_conversion"`` / ``"same_step_diff"`` /
    ``"same_step_sum"`` / ``"same_step_ratio"`` / ``"any_successful_step"``
    或 ``None``（无出处）。
    gate 的 ``unresolved[].reason`` 可以用它区分"真编造"和"识别到派生"——
    让收紧阈值时有更细粒度的误报分析依据。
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
    if _unit_scaled_in_values(v, values):
        return "unit_conversion"
    if _same_step_diff(values, v):
        return "same_step_diff"
    if _same_step_sum(values, v):
        return "same_step_sum"
    if _same_step_ratio(values, v):
        return "same_step_ratio"
    if _value_in_any_other_step(v, sid, by_step):
        return "any_successful_step"
    return None


def _value_in_any_other_step(v: float, sid: str,
                             by_step: dict[str, list[float]]) -> bool:
    """值是否在**除 sid 外**的任一成功步骤里直接存在/单位换算命中。

    q_category_orders 真实基线：``691.33`` 挂 loop_s5，实际在 loop_s8/loop_s12。
    这是模型引用错步骤（非编造），按"任一成功步骤存在即算有源"放行。
    只放行直接匹配 + 单位换算，**不放行加减法**——否则任意成功步骤有任意两数
    就能拼出编造值。兜底只用于 strict 层的误报校准，不改变 traced 语义。
    """
    for other_sid, other_values in by_step.items():
        if other_sid == sid:
            continue
        if any(abs(t - v) <= max(1e-6, 0.01 * abs(v)) for t in other_values):
            return True
        if _unit_scaled_in_values(v, other_values):
            return True
    return False


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    """读字段：对象走属性、dict 走同名键。

    生产侧（AgentState）与离线复核（state.model_dump 的纯 dict）共用同一套
    出处判定，避免两边各写一份 getattr 导致口径漂移。
    """
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def ground_index(tool_results: Any, findings: Any) -> tuple[list[float], dict[str, list[float]]]:
    """溯源索引：**(全局出处集合, 按步骤 id 的出处集合)**。

    「出处」= **成功工具结果的输出** + **经核对的** finding evidence 取值。
    只认成功结果；evidence.value 只有在它声称的 SQL 步骤输出里真能找到同一个数
    时才算出处（防止模型把编造值写进 evidence 给自己作证）。
    """
    out: list[float] = []
    by_step: dict[str, list[float]] = {}
    for r in (tool_results or []):
        if _attr(r, "status", "") != "SUCCESS":
            continue
        blob = json.dumps(_attr(r, "output") or {}, ensure_ascii=False, default=str)
        nums = [v for v in (as_float(t) for t in number_tokens(blob)) if v is not None]
        out.extend(nums)
        sid = str(_attr(r, "step_id", "") or "")
        if sid:
            by_step.setdefault(sid, []).extend(nums)
    for f in (findings or []):
        for ev in (_attr(f, "evidence") or []):
            v = as_float(str(_attr(ev, "value", "") or ""))
            if v is None:
                continue
            sid = str(_attr(ev, "sql_id", "") or "")
            if not sid or sid not in by_step:
                continue
            if any(abs(t - v) <= max(1e-6, 0.01 * abs(v)) for t in by_step[sid]):
                out.append(v)
    return out, by_step


def is_year_like(token: str) -> bool:
    """四位整数且落在 1900–2100：报告里的**年份**，不是业务量。"""
    if not re.fullmatch(r"\d{4}", token):
        return False
    return 1900 <= int(token) <= 2100


def ungrounded_numbers(report_text: Any, tool_results: Any, findings: Any, *,
                       min_abs: float = 1000.0, rel_tol: float = 0.01,
                       limit: int = 20) -> list[str]:
    """报告正文里**在全部证据中都找不到出处**的大额数值（去重、保序、限量）。

    与 eval 的 `max_ungrounded_numbers` 共用同一实现：生产侧 Reporter 定稿前
    用同一口径拦截/标记无源大额数字，离线评测用同一口径判定，避免"线上放行、
    离线判红"的两套标准。

    参数选择：
    - `min_abs=1000`：结构性小数（百分比、TOP 10、步骤号）不追；
      大额数字编造才是幻觉特征。
    - 年份另行排除（`is_year_like`）：`2024 年 Q3` 不是业务量。
    - `rel_tol=0.01`：吸收四舍五入/单位换算后的呈现差异。
    """
    if not report_text:
        return []
    _raw_ground, by_step = ground_index(tool_results, findings)
    raw_ground = list(_raw_ground)
    for r in (tool_results or []):
        if _attr(r, "status", "") != "SUCCESS":
            continue
        output = _attr(r, "output")
        rows = output.get("rows") if isinstance(output, dict) else None
        if not isinstance(rows, list) or not (1 <= len(rows) <= 2000):
            continue
        if not all(isinstance(row, dict) for row in rows):
            continue
        columns = [k for k, v in rows[0].items()
                   if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if not (1 <= len(columns) <= 64):
            continue
        if len(rows) <= 200:
            for col in columns:
                col_vals = [float(row.get(col))
                            for row in rows
                            if isinstance(row.get(col), (int, float))
                            and not isinstance(row.get(col), bool)]
                for i in range(len(col_vals)):
                    for j in range(i + 1, len(col_vals)):
                        raw_ground.append(col_vals[i] - col_vals[j])
        for col in columns:
            running = 0.0
            for row in reversed(rows):
                v = row.get(col)
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    continue
                running += float(v)
                raw_ground.append(running)
    ground: list[float] = list(raw_ground)
    ground_tol: list[float] = [0.0] * len(raw_ground)
    for n in raw_ground:
        for factor in (10_000.0, 100_000_000.0, 100.0):
            if abs(n) >= factor:
                ground.append(n / factor)
                tol = _UNIT_ROUND_TOL if factor in (10_000.0, 100_000_000.0) else 0.0
                ground_tol.append(tol)
            ground.append(n * factor)
            ground_tol.append(0.0)
    report_tokens = list(number_tokens(str(report_text)))
    report_int_multipliers: list[int] = []
    for tok in report_tokens:
        fv = as_float(tok)
        if fv is None or not (1 <= abs(fv) <= 10_000) or is_year_like(tok):
            continue
        if abs(fv) >= min_abs:
            continue
        if abs(fv - round(fv)) <= 1e-9 and round(fv) not in report_int_multipliers:
            report_int_multipliers.append(int(round(fv)))
    _assumption_base = len(raw_ground)
    for r in (tool_results or []):
        if _attr(r, "status", "") != "SUCCESS":
            continue
        output = _attr(r, "output")
        rows = output.get("rows") if isinstance(output, dict) else None
        if not isinstance(rows, list) or not (1 <= len(rows) <= 500):
            continue
        if not all(isinstance(row, dict) for row in rows):
            continue
        all_vals: list[float] = []
        for row in rows:
            for v in row.values():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    all_vals.append(float(v))
        int_multipliers: list[float] = []
        for v in all_vals:
            if not (1 <= abs(v) <= 10_000):
                continue
            if abs(v) >= 1000:
                continue
            if abs(v - round(v)) <= 0.5:
                m_int = int(round(v))
                if m_int in report_int_multipliers and float(m_int) not in int_multipliers:
                    int_multipliers.append(float(m_int))
        if not int_multipliers:
            continue
        row_groups: list[list[float]] = []
        for row in rows:
            big = [float(v) for v in row.values()
                   if isinstance(v, (int, float)) and not isinstance(v, bool)
                   and abs(float(v)) >= 10_000]
            if big:
                row_groups.append(big)
        emitted = 0
        for vals in row_groups:
            row_emitted = 0
            for b in vals:
                for d in vals:
                    if b == d:
                        continue
                    for m in int_multipliers:
                        inc = m * d - b
                        if inc <= 0:
                            continue
                        raw_ground.append(inc)
                        emitted += 1
                        row_emitted += 1
                        if row_emitted >= 64:
                            break
                    if row_emitted >= 64:
                        break
                if row_emitted >= 64:
                    break
            if emitted >= 64 * 32:
                break
    if len(raw_ground) > _assumption_base:
        for n in raw_ground[_assumption_base:]:
            for factor in (10_000.0, 100_000_000.0, 100.0):
                if abs(n) >= factor:
                    ground.append(n / factor)
                    ground_tol.append(_UNIT_ROUND_TOL if factor in (
                        10_000.0, 100_000_000.0) else 0.0)
                ground.append(n * factor)
                ground_tol.append(0.0)
    seen: set[str] = set()
    bad: list[str] = []
    for tok in number_tokens(str(report_text)):
        v = as_float(tok)
        if v is None or abs(v) < min_abs or is_year_like(tok):
            continue
        if any(abs(g - v) <= max(1e-6, rel_tol * abs(v), t)
               for g, t in zip(ground, ground_tol)):
            continue
        if any(_same_step_diff(values, abs(v)) for values in by_step.values()):
            continue
        if tok in seen:
            continue
        seen.add(tok)
        bad.append(tok)
        if len(bad) >= limit:
            break
    return bad


def replace_number_tokens(text: str, tokens: Any, placeholder: str) -> tuple[str, int]:
    """把正文里命中的数值字面量替换成占位符，返回 (新文本, 替换次数)。

    只替换**完整 token**（与 `number_tokens` 同一正则），避免把 `1,245`
    误替换进 `1,245,000` 这类更长的数字。
    """
    token_set = set(tokens or [])
    if not text or not token_set:
        return text or "", 0
    count = 0

    def _sub(match: re.Match[str]) -> str:
        nonlocal count
        if match.group(0) in token_set:
            count += 1
            return placeholder
        return match.group(0)

    return _NUMBER_RE.sub(_sub, text), count
