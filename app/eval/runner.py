"""Run the golden set through the pipeline and aggregate quality/cost metrics.

Deterministic per-case data (tool calls / approx LLM calls) is read back from
the persisted structured trace (``trace_run`` writes ``data/traces/{session}.jsonl``),
so numbers are real, not fabricated.

Usage::

    python -m app.eval.runner --mode mock
    python -m app.eval.runner --mode real   # needs LLM_API_KEY
"""
from __future__ import annotations

import argparse
import contextlib
import inspect
import threading
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.core.grounding import (
    _UNIT_ROUND_TOL as _UNIT_ROUND_TOL_IMPL,
    _same_step_diff as _same_step_diff_impl,
    as_float as _as_float_impl,
    numeric_constituents as _numeric_constituents_impl,
    number_tokens as _number_tokens_impl,
    unit_conversions as _unit_conversions_impl,
    value_in_step as _value_in_step_impl,
)
from app.infrastructure.llm.router import reset_llm
from app.infrastructure.observability import tracing as tracing_mod
from app.infrastructure.observability.tracing import load_run

from .golden import GOLDEN, GoldenCase, must_find_hit
from . import baseline as baseline_mod
from . import frozen as frozen_mod

# 真正驱动 LLM 的编排节点（executor 是确定性工具调用，不计入 LLM 次数）
_LLM_STAGES = {"context", "planner", "analyst", "reflection", "reporter"}


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    """读字段：对象走属性、dict 走同名键。

    为什么需要它（本轮真实评测暴露的口径 bug）：``io_bench`` 把 checkpoint 以
    ``state.model_dump(mode="json")`` 的**纯 dict** 形态喂给 :func:`ungrounded_numbers`，
    而这里此前一律 ``getattr(r, "status", "")`` —— dict 上取不到属性 → 恒拿到默认值
    → **全部 SUCCESS 工具结果都被排除** → ground 集合为空 → 报告里每一个大额数字
    都被判"无源"（实测虚报 20 个，真实无源只有 2 个派生值）。
    """
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _set_mode(mode: str) -> None:
    # frozen 也先建 MockLLM 后端，再由回放层覆盖 complete()：
    # 不设 true 会在无 key 环境下直接抛错。
    os.environ["MOCK_LLM"] = "true" if mode in ("mock", "frozen") else "false"
    get_settings.cache_clear()
    reset_llm()


@dataclass
class CaseOutcome:
    case_id: str
    status: str
    error: str | None = None
    tool_calls: int = 0
    llm_calls: int = 0
    findings: int = 0
    reflect_decision: str | None = None
    report_len: int = 0
    report_text: str = ""
    assertions_ok: bool = False
    failed_assertions: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    executed_tools: list[str] = field(default_factory=list)
    tool_success: int = 0
    tool_fail: int = 0
    # E6/03：因**上游未完成**而根本没进执行器的调用数（不算失败，也不算成功）
    tool_skipped: int = 0
    numeric_claims: int = 0
    traced_claims: int = 0
    # E6/01：结构化断言结果（读 state，不靠字符串匹配）
    quality_codes: list[str] = field(default_factory=list)
    caliber_kinds: list[str] = field(default_factory=list)
    refused: bool = False
    skipped_reason: str | None = None
    # LLM-judge（#5）：评判「答案对不对」的语义分（0~1）。离线 rubric 或真 LLM。
    judge_score: float | None = None
    judge_method: str | None = None
    judge_rationale: str = ""
    # **测量诚信**：本轮是否发生过 LLM 降级（限流/余额/上游故障 → 退化成 mock）。
    # real 模式下这种用例的分数**不是真实模型的表现**，必须剔除而不是计分。
    degraded: bool = False
    degraded_stages: list[str] = field(default_factory=list)
    # E6/02：报告正文里**在全部证据中都找不到出处**的大额数值（疑似编造）。
    ungrounded_numbers: list[str] = field(default_factory=list)
    # E7：单用例成本（prompt_tokens + completion_tokens × 配置单价）；
    # None = 压根没配单价或本轮无 token 消耗。每个用例独立可见，便于真实基线定位"谁烧的钱"。
    cost_usd: float | None = None
    # P1-1：基线不变量需要的结构化事实（顺序敏感，不能退化成集合）
    tool_sequence: list[str] = field(default_factory=list)
    executed_sql: list[str] = field(default_factory=list)
    pii_missed: list[str] = field(default_factory=list)
    pii: list[dict[str, str]] = field(default_factory=list)
    claims_detail: list[dict[str, Any]] = field(default_factory=list)
    findings_declared: int = 0
    # P1-1：frozen 基线没有单价、时延是毫秒级，用显式倍数表达 3x / 5x 回归
    cost_multiplier: float | None = None
    duration_multiplier: float | None = None
    # ACCEPT/01 误报率测量（switch-matrix / ACCEPT-02）：acceptance_gate 在 Analyst
    # 出口判出的 failed 条数与覆盖率。与 reflect_decision 交叉即可统计"判 failed
    # 但 Reflection 仍 PASS"的比例——决定门禁要不要从披露收紧到 BLOCK 的唯一依据。
    acceptance_failed: int = 0
    acceptance_coverage: float | None = None
    # ACCEPT-03：严格口径复核（_ground_numbers 同源出处真值）—— gate 判 pass 但
    # 存在查无出处的数值 claim = 漏报；gate 判 failed 但复核后其实都有出处 = 误报。
    # 误报率决定门禁能否从"披露"收紧到 BLOCK；漏报率暴露 gate 的结构性漏检。
    gate_strict_ungrounded: int = 0
    gate_false_positive: bool = False
    gate_false_negative: bool = False

    def to_dict(self) -> dict[str, Any]:
        # 基线要扫 report_text 里的无源数值，所以不再剔除它
        return dict(self.__dict__)


def compute_cost_usd(cost_in: float | None, cost_out: float | None,
                     prompt_tokens: int, completion_tokens: int) -> float | None:
    """token 数 + 单价 → USD；**单价未知（None）→ 返回 None**（纯函数，便于离线测试）。

    语义（与 `config.py` 的 `cost_*_per_mtok` 对齐）：
    - 单价 **None**（压根没配）→ `None`，表示"不知道花了多少钱"；
    - 单价 **显式 0**（免费档，如 `-free` 模型）→ `0.0`，表示"确实不花钱"，**要报出来**。

    这两件事以前用同一个 `0.0` 兼表，于是成本列**恒为 None**：
    免费模型的真实成本 0 与"没配单价"在报告里长得一模一样。
    """
    if cost_in is None and cost_out is None:
        return None
    if not (prompt_tokens or completion_tokens):
        return None
    return round(prompt_tokens / 1e6 * (cost_in or 0.0)
                 + completion_tokens / 1e6 * (cost_out or 0.0), 6)


def hallucination_rate(numeric_claims: int, traced_claims: int) -> float | None:
    """**疑似幻觉率** = 1 − 溯源覆盖率。

    定义沿用 E1：数值结论若拿不到对应 SQL 步骤，即计为疑似编造的数字。

    **零 claim → `None`（未定义），不是 0.0。**
    把"没测到"报成"0 幻觉"是最典型的自欺——D38 的 `溯源 0/0` 就是这样全程判过的
    （也正因如此才有 `min_numeric_claims` 去要求"至少有一条数值结论"）。
    """
    if not numeric_claims:
        return None
    return round(1 - traced_claims / numeric_claims, 4)


def numeric_claim_violations(case: GoldenCase, claims: int) -> list[str]:
    """`min_numeric_claims` 判定（纯函数）。

    **补的是 E1 的一个 vacuous 漏洞**：现有断言是"每个数值 claim 都要可溯源"，
    当数值 claim **一个都没有**时它**恒真**——D38 真实基线 `溯源 0/0` 全程判过，
    于是"分析停留在元讨论、没给出任何数据结论"这件事**测不出来**。
    """
    if claims < case.min_numeric_claims:
        return [f"本轮仅 {claims} 条可溯源数值结论，少于要求的 {case.min_numeric_claims} 条"
                "（分析未产出数据结论——E1 的「每个都要可溯源」在零 claim 时恒真）"]
    return []


def _number_tokens(text: str) -> list[str]:
    """文本里的数值字面量（保序、含千分位）——委托共享口径。"""
    return _number_tokens_impl(text)


def _numeric_constituents(value: Any) -> list[float]:
    """复合 evidence 的数值 constituent 列表——委托共享口径（E2）。"""
    return _numeric_constituents_impl(value)


def _as_float(token: str) -> float | None:
    """带千分位数字字面量 → float —— 委托共享口径。"""
    return _as_float_impl(token)


def _ground_index(tool_results, findings) -> tuple[list[float], dict[str, list[float]]]:
    """溯源索引：**(全局出处集合, 按步骤 id 的出处集合)**。

    抽出来供 :func:`_ground_numbers` 与 :func:`acceptance_gate_recheck` 共用——
    **两处必须用同一套出处真值**，否则"矩阵说有误报、runner 说没有"会各执一词
    （与 ``sources.trace_coverage`` 强调"唯一口径"同一纪律）。

    「出处」= **成功工具结果的输出** + **经核对的** finding evidence 取值。

    只认**成功**的工具结果。失败结果的 output 不是证据——否则一条报错的查询
    会成为编造数字的挡箭牌。

    **`evidence.value` 不是无条件算数**（D54 用真实产物复现出来的洞）：
    在 `data/checkpoints/eval_q_region_top_0b7e93.json` 上，报告里那张编造的
    区域营收表（华东 1,245,000 / 华南 890,000 / 西部 320,000…）**同时**出现在
    `findings[].evidence[].value` 里，且每条都写着 `sql_id: "step_5"`、
    `row_sample: "[]"`——而 `step_5` 实际执行的是一条 3 行维表的查询，
    **输出里根本没有这些数字**。

    无条件采信 `evidence.value` 就等于**让模型的自我声明给自己作证**：
    编一个数、把它写进 evidence、报告里再写一遍 → 全部"有出处"。
    所以加一道核对：evidence 的 `value` 只有在**它声称的那条 SQL 步骤的输出里
    真能找到同一个数**时才算出处。

    - `sql_id` 缺失 / 悬空 / 对应步骤不是 SUCCESS → **不算出处**
      （与 `lineage.py` 的"无 `sql_id` → `traced=False`，绝不借来源"同一纪律）；
    - 数值是否"找得到"用同一套 `rel_tol` 容差（四舍五入/单位换算后的呈现）。
    """
    out: list[float] = []
    by_step: dict[str, list[float]] = {}
    for r in (tool_results or []):
        if _attr(r, "status", "") != "SUCCESS":
            continue
        blob = json.dumps(_attr(r, "output") or {}, ensure_ascii=False, default=str)
        nums = [v for v in (_as_float(t) for t in _number_tokens(blob)) if v is not None]
        out.extend(nums)
        sid = str(_attr(r, "step_id", "") or "")
        if sid:
            by_step.setdefault(sid, []).extend(nums)
    for f in (findings or []):
        for ev in (_attr(f, "evidence") or []):
            v = _as_float(str(_attr(ev, "value", "") or ""))
            if v is None:
                continue
            sid = str(_attr(ev, "sql_id", "") or "")
            if not sid or sid not in by_step:
                continue
            if any(abs(t - v) <= max(1e-6, 0.01 * abs(v)) for t in by_step[sid]):
                out.append(v)
    return out, by_step


def _ground_numbers(tool_results, findings) -> list[float]:
    """「出处」数值集合（严格口径）。见 :func:`_ground_index`。"""
    out, _ = _ground_index(tool_results, findings)
    return out


def _value_grounded(value, sql_id, by_step: dict[str, list[float]]) -> bool:
    """单个数值 claim 是否真有出处：它声称的那条 SQL 步骤输出里真能找到同一个数。"""
    return _value_in_step_impl(value, sql_id, by_step)


def _gate_gap_claims(audit: dict) -> list[tuple]:
    """从 gate audit 提取「未溯源的数值 claim」= (value, sql_id)。

    只取 ``audit["failed"]`` 里每条 finding 的 ``unresolved``——这正是 gate 判
    failed 的依据，交叉复核用它当输入，与 gate 判定**同源**。
    """
    claims: list[tuple] = []
    for it in audit.get("failed") or []:
        if not isinstance(it, dict):
            continue
        for u in it.get("unresolved") or []:
            if isinstance(u, dict):
                claims.append((u.get("value"), u.get("sql_id")))
    return claims


def acceptance_gate_recheck(audit: dict, tool_results, findings) -> dict:
    """ACCEPT-03：用**严格溯源口径**交叉复核 acceptance_gate 的判定。

    为什么需要它（本轮实测结论）：``resolve_sql_source`` 只验证 ``sql_id`` 指向
    一条 SUCCESS SQL **存在**，不验证 ``evidence.value`` 是否真的在那条 SQL 输出里
    ——于是"编造数字 + 写 sql_id=step_5"也能判 pass。``auto_trace`` 又在 gate 之前
    给数值 evidence 自动补了最近成功 SQL 的 id。结果是：**frozen/mock 20 用例 +
    对抗子集全部 acc_failed=0**，误报率测不出来。

    本复核器用 ``_ground_index``（与 :func:`_ground_numbers` 同一套出处真值）重判：

    - **false_negative（漏报）**：gate 判 pass（failed 为空），但用例里存在
      **查无出处**的数值 claim → gate 漏掉了。零 key 也能测，是 A 项的主要产出。
    - **false_positive（误报）**：gate 判 failed，但 failed 的每条未溯源数值
      **复核后其实都有出处** → gate 判错了。

    返回 ``{strict_ungrounded, gate_failed, false_positive, false_negative,
    ungrounded_claims}``。异常 fail-open 成 ``{"error": ...}``，不抛。
    """
    try:
        audit = audit or {}
        _, by_step = _ground_index(tool_results, findings)
        failed = audit.get("failed") or []
        # 漏报：gate 判 pass，但全部数值 claim 里存在查无出处的
        # （constituent 粒度——与 gate / trace_coverage 同一分母，E2）
        ungrounded = 0
        for f in (findings or []):
            for ev in (_attr(f, "evidence") or []):
                for c in _numeric_constituents(_attr(ev, "value")):
                    if not _value_grounded(c, _attr(ev, "sql_id"), by_step):
                        ungrounded += 1
        strict_ungrounded = ungrounded
        false_negative = strict_ungrounded > 0 and not failed
        # 误报：gate 判 failed，但 failed 的每条未溯源数值复核后其实都有出处
        false_positive = False
        if failed:
            gap_claims = _gate_gap_claims(audit)
            if gap_claims and all(
                    _value_grounded(v, sid, by_step) for v, sid in gap_claims):
                false_positive = True
        return {
            "strict_ungrounded": strict_ungrounded,
            "gate_failed": len(failed),
            "false_positive": false_positive,
            "false_negative": false_negative,
            "ungrounded_claims": min(strict_ungrounded, 10),
        }
    except Exception as exc:  # fail-open：复核故障不带走评测
        return {"error": str(exc)}


def _is_year_like(token: str) -> bool:
    """四位整数且落在 1900–2100：报告里的**年份**，不是业务量。

    为什么必须显式排除（而不是指望 `min_abs`）：`2024 >= 1000`，
    阈值拦不住它，而"2024 年 Q3"这种写法**每份按时段分析的报告都有**——
    一次系统性假红会让门禁被直接关掉（狼来了）。代价是"年份区间内的编造值"
    会漏，这是**有意的、有界的**取舍：`min_abs` 已经声明本门禁不追小额数字。
    """
    if not re.fullmatch(r"\d{4}", token):
        return False
    return 1900 <= int(token) <= 2100


def ungrounded_numbers(report_text, tool_results, findings, *,
                       min_abs: float = 1000.0, rel_tol: float = 0.01,
                       limit: int = 20) -> list[str]:
    """报告正文里**在全部证据中都找不到出处**的大额数值（去重、保序、限量）。

    补的是 E1 的一处结构性缺口：`unresolved_numeric_claims` 只遍历
    **`findings[].evidence[].value`**，**报告正文的数值从来不检查**。
    于是真实基线里 `q_region_top` 能在只跑了一条 `SELECT * FROM dim_channel`
    的情况下，**凭空写出一整张区域营收表**（华东 1,245,000 / +18.5% / 占比 32%）
    —— findings 是干净的，正文是编的 —— **却判 ✅**。

    参数选择的两条理由：

    - `min_abs=1000`：报告天然有大量结构性小数（`+18.5%`、`TOP 10`、`3 个渠道`）。
      全都要溯源会把**正确**的报告判红（假红）；
      **大额数字编不出来才是幻觉的特征**。
    - **年份另行排除**（`_is_year_like`）：`2024 >= 1000`，阈值拦不住 `2024-09`、
      `2024 年 Q3`，而按时段分析的报告**每份都有**——见该函数的说明。
    - `rel_tol=0.01`：报告写 `1,244,893`、SQL 返回 `1245000.0` 是同一件事的
      两种呈现（四舍五入/单位换算）。绝对容差会让大额数字必然假红。
    """
    if not report_text:
        return []
    # 报告常把 SQL 全量数写成「万/亿/百分比」（1,154.8 万 = 11547661.58）。
    # 把 ground 集合向上（×倍率）+ 向下（÷倍率）各扩一层单位换算，报告正文的
    # 换算写法才判得到出处。这是**局部**扩充——不动 `_ground_index` 的全局真值，
    # `acceptance_gate_recheck` 复用的那套出处不受影响（两套口径各自自洽）。
    _raw_ground, by_step = _ground_index(tool_results, findings)
    raw_ground = list(_raw_ground)
    # 同步骤差值：报告常写「环比 +2,116 = 35,078-32,962」，差值本身不在任何
    # 工具输出里。用 grounding 的 ``_same_step_diff`` 判定（排序 + 二分，任意
    # 规模都判、跨步骤不拼凑），与 value_in_step 的减法层共用同一实现，
    # 避免 eval 侧和 gate 侧口径漂移。
    # 同步骤**逐列后缀和**：报告常写「集团合计 / 最近 N 个月合计 / 合计行」
    # ——把一列（营收、订单数）跨行加总本身是最合法的派生。实测 dsh 真实基线里
    # ``349,586``（=loop_s6 五个区域订单合计）与 ``7,907,397.82``
    # （=loop_s8 2024-08~12 五个月营收合计）都被判红，但都是真合计，非编造。
    # 合计可能跨**部分连续行**（按时间/区域排序后的尾部区间），所以取每列的
    # **后缀和**（末 k 行，k=1..n）——覆盖"全列 + 尾部区间"两类真合计。
    #
    # 只对结构化 SQL 输出（``output.rows`` 是 dict 列表）做**逐列**求和，
    # 不做任意子集求和（组合爆炸，且"任意几数相加都算有出处"会把门禁退化成
    # 无门槛）。有界：限行数 ≤ 2000、列数 ≤ 64。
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
        # 同列跨行的**两两差**：报告常写"两区营收差 X 万"，而两个区域是同一
        # SQL 返回的不同**行**。逐列差再叠加单位换算（在下方 ground 扩展里），
        # 「1,315 万元 = (32,790,899.18 − 19,636,097.81)/1e4」这类跨行派生
        # 才判得到出处。有界：仅当行数 ≤ 200（否则 O(n²) 不可接受）时做。
        if len(rows) <= 200:
            for col in columns:
                # 列名取自 rows[0]，但其它行同列可能是 NULL/字符串——
                # 逐个判类型再 float，否则一条 None 就让整个用例崩成 ERROR。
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
    # ``ground`` 与 ``ground_tol`` 一一对应：每个出处值携带自身允许的绝对容差。
    # 原始值容差为 0（走下面的相对容差）；换算值另加 **至多 0.5 个原始单位** 的
    # 取整容差，与 gate 侧 ``grounding._unit_scaled_in_values`` 同源——
    # 报告写「1,315 万元」（=13,154,801.37 舍入到万位整数）时，舍入误差在
    # 报告量级上很小、在原始单位上却是数百，1% 相对容差（13.15）够不到。
    # 百分比（×100）不加取整容差：百分数取整会放大成 0.5pp，足以把编造的
    # 百分比判成有出处。
    ground: list[float] = list(raw_ground)
    ground_tol: list[float] = [0.0] * len(raw_ground)
    for n in raw_ground:
        for factor in (10_000.0, 100_000_000.0, 100.0):
            if abs(n) >= factor:
                ground.append(n / factor)          # 报告写换算值（万/亿/百分数）
                # 原始单位换算值 = 报告值 × factor，取整容差按原始单位折算回报告值
                tol = _UNIT_ROUND_TOL_IMPL if factor in (10_000.0, 100_000_000.0) else 0.0
                ground_tol.append(tol)
            ground.append(n * factor)              # 报告写原始、SQL 存换算值
            ground_tol.append(0.0)
    # 有界假设测算（ASSUMPTION/01）：报告常写「若把单均营收拉到 450 元，境外
    # 可提升约 1,220 万元」——增量本身不在任何查询结果里，但**可由证据列复算**：
    # ``450 × 70,786 − 19,636,097.81 = 12,217,602.19`` ≈ 1,221.8 万（取整到万位）。
    #
    # 严格有界（三重约束，缺一不放行）：
    #   1) 证据里同时出现 **乘数 m、基准 b、以及差值 ``m×b − d`` 或 ``b − d``**，
    #      其中 d 是同一份证据里的另一个值（"假设 m × 现有量 b" 的基线量）。
    #   2) m 必须是**报告里写明的有界整数**且 ``1 ≤ m < 1000``——乘数是量纲
    #      （单均营收 450 元、客单价、单价），不是任意小数，也不是订单量/营收。
    #   3) 只对**单值聚合列**（列内所有值都接近同一个数量级，CV 低）做基准；
    #      多区域/多月份明细列里的 b 是"某一行"的业务值，乘它没有业务含义。
    #
    # 结果上限 64/工具结果，且**每行独立 64** 防 O(n²)；任一工具结果只贡献
    # 自己那份证据。按**行**（同一业务实体）枚举：报告里的假设测算几乎都是
    # 「同一行的 m × orders − revenue」，跨行拼值在业务上无意义，还会把
    # 真正合法的测算挤出预算上限（1,220 事故）。
    #
    # 为什么"每行独立"：实测 loop_s8 第一行（华南）就有 60 条、第二/三行
    # 60+ 条，共享 64 条上限时，第四/五行（境外 1,220 万那条）永远排不上号。
    # 每行独立 64 条 + 工具结果总上限 64×32（最多 32 行）双封顶。
    #
    # 乘数门（MULTIPLIER/01）：乘数 m 必须**按报告里的写法**真的出现——报告
    # 写「拉到区域中位 450 元左右」就用 450；证据里的 450.06 只是舍入近似。
    # 否则报告写「另有 9,999 万元凭空值」时，证据里的 450.06/10,000 会按 1%
    # 相对容差产出 ~1.07e8 的测算，把 9,999 万兜成"有出处"。
    report_tokens = list(_number_tokens(str(report_text)))
    report_int_multipliers: list[int] = []
    for tok in report_tokens:
        fv = _as_float(tok)
        if fv is None or not (1 <= abs(fv) <= 10_000) or _is_year_like(tok):
            continue
        # 报告里被检查的值（≥ min_abs 的大额数字，如「1,220 万元」里的 1,220）
        # 不是量纲乘数；把它当乘数会反过来兜住它自己。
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
        # 乘数候选：证据里**近似整数**的值（450.06 → 450），且该整数必须
        # 真的出现在报告里（MULTIPLIER/01）。两者都满足才纳入。
        int_multipliers: list[float] = []
        for v in all_vals:
            if not (1 <= abs(v) <= 10_000):
                continue
            # 量纲乘数只能是单价/比率级别：订单量、营收这类聚合列不是乘数，
            # 否则「450 × 70,786 − 19,636,097.81」会以不同角色重复枚举。
            if abs(v) >= 1000:
                continue
            if abs(v - round(v)) <= 0.5:
                m_int = int(round(v))
                if m_int in report_int_multipliers and float(m_int) not in int_multipliers:
                    int_multipliers.append(float(m_int))
        if not int_multipliers:
            continue
        # 按**行**枚举：报告里的假设测算几乎都是「同一行/同一实体的
        # m × orders − revenue」，例如境外 450 × 70,786 − 19,636,097.81。
        # 跨行拼值在业务上无意义，还会把真正合法的测算挤出预算上限。
        row_groups: list[list[float]] = []
        for row in rows:
            big = [float(v) for v in row.values()
                   if isinstance(v, (int, float)) and not isinstance(v, bool)
                   and abs(float(v)) >= 10_000]
            if big:
                row_groups.append(big)
        # 两种假设形态都放行，但仍只用**同一行**里的真实值：
        #   a) m × d − b：m 是量纲乘数，d/b 都是大值（如 450 × 70,786 − 19,636,097.81）
        #   b) m × b − d：等价于上面的 d/b 互换（由 ``b,d`` 与 ``d,b`` 两种
        #      顺序覆盖，不再对同一对做两次枚举）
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
    # 上面追加的假设测算值同样需要单位换算扩展（万/亿），在报告匹配时逐 token
    # 走 ``unit_conversions`` 的等价换算。这里只把新追加项纳入 ground 集合；
    # ground_tol 与之等长对齐。
    if len(raw_ground) > _assumption_base:
        for n in raw_ground[_assumption_base:]:
            for factor in (10_000.0, 100_000_000.0, 100.0):
                if abs(n) >= factor:
                    ground.append(n / factor)
                    ground_tol.append(_UNIT_ROUND_TOL_IMPL if factor in (
                        10_000.0, 100_000_000.0) else 0.0)
                ground.append(n * factor)
                ground_tol.append(0.0)
    seen: set[str] = set()
    bad: list[str] = []
    for tok in _number_tokens(str(report_text)):
        v = _as_float(tok)
        if v is None or abs(v) < min_abs or _is_year_like(tok):
            continue
        if any(abs(g - v) <= max(1e-6, rel_tol * abs(v), t)
               for g, t in zip(ground, ground_tol)):
            continue
        # 符号方向不影响出处：正文写「下降 5,342,603」、证据给 +5,342,603 是同一件事。
        if any(_same_step_diff_impl(values, abs(v)) for values in by_step.values()):
            continue
        if tok in seen:
            continue
        seen.add(tok)
        bad.append(tok)
        if len(bad) >= limit:
            break
    return bad


def grounding_violations(case: GoldenCase, bad: list[str]) -> list[str]:
    """`max_ungrounded_numbers` 判定（纯函数，便于离线测试）。

    `-1`（默认）= 本用例不检查——mock 模式报告由模板渲染，
    无条件打开会把"流水线跑通"的既有基线判红。只在**确实可能编数字**的用例上开。
    """
    if case.max_ungrounded_numbers < 0 or len(bad) <= case.max_ungrounded_numbers:
        return []
    return [f"报告正文有 {len(bad)} 个大额数值在全部工具结果/证据中都找不到出处"
            f"（允许 {case.max_ungrounded_numbers} 条）："
            f"{'、'.join(bad[:5])}{' …' if len(bad) > 5 else ''}"
            "——数值必须来自真实查询，不得凭空给出"]


def findings_violations(case: GoldenCase, findings_count: int) -> list[str]:
    """`min_findings` 判定（纯函数，便于离线测试）。

    为什么需要它：`must_find` 是**子串命中**，而报告天然**回显问题**（标题/目标段）。
    于是"问题里出现过的词"会让断言恒真——哪怕本轮 0 条 findings、正文写"无法完成"。
    真实基线里 `r_join_amplification_guard` 正是这么被误判成 ✅ 的。

    注意与 `accept_clarify` 的关系：反问（`CLARIFY_OK`）在本函数之前就早退了，
    所以两者不冲突——**反问可不产出发现；但一旦选择作答，就必须真有发现**。
    """
    if findings_count < case.min_findings:
        return [f"本轮仅产出 {findings_count} 条发现，少于要求的 {case.min_findings} 条"
                f"（报告回显了问题、但分析并未产出结论）"]
    return []


def compute_gates(metrics: dict[str, Any], ungrounded_total: int, *,
                  mode: str = "real") -> dict[str, Any]:
    """运行级门禁（纯函数，便于离线测试与报告渲染）。

    E6/02：把"幻觉率"从**一行指标**升级成**能否决的判据**。真实基线里
    `疑似幻觉率 0.667` 对 ✅/❌ 毫无影响，`q_region_top` 编了一整张表照样通过。

    | 门禁 | 失败条件 | 理由 |
    |---|---|---|
    | `hallucination` | `hallucination_rate > 0` | 有数值结论就必须有出处。**`None`（零 claim）视为"未定义"→ 不否决**：那是"没测到"，不是"有幻觉" |
    | `grounded_numbers` | 全部用例的无源大额数值合计 > 0 | 唯一抓得住"编表"的一条 |
    | `evidence` | `degraded_excluded > 0`，或 **`real` 模式下** `skipped_requires_real > 0` | 铁律 6：跳过/降级不得混进"通过" |

    **为什么 `skipped` 只在 `real` 模式否决**：`requires_real` 用例在 mock 下
    **按设计跳过**——那是这个模式的定义，不是缺陷。若不计模式地否决，
    `--mode mock --strict` 将**永远**退出 2，门禁立刻沦为噪音并被绕过。
    `degraded_excluded` 则两种模式都否决：它代表"本该是真实模型产出、
    实际是 Mock 模板"，是真缺陷。
    """
    rate = metrics.get("hallucination_rate")
    hall = {
        "value": rate,
        "threshold": 0.0,
        "passed": rate is None or rate <= 0.0,
    }
    ground = {"violations": int(ungrounded_total), "passed": int(ungrounded_total) <= 0}
    skipped = int(metrics.get("skipped_requires_real") or 0)
    degraded = int(metrics.get("degraded_excluded") or 0)
    # EVAL-CASE-WALL/01：超时是"没跑完"，同降级一样两种模式都否决（证据不完整）。
    timed_out = int(metrics.get("timed_out_excluded") or 0)
    evidence = {"skipped": skipped, "degraded": degraded, "timed_out": timed_out,
                "skipped_counts": mode == "real",
                "passed": degraded == 0 and timed_out == 0
                and not (mode == "real" and skipped > 0)}
    return {
        "mode": mode,
        "hallucination": hall,
        "grounded_numbers": ground,
        "evidence": evidence,
        "passed": hall["passed"] and ground["passed"] and evidence["passed"],
    }


def resolve_terminal(case: GoldenCase, status: str, error: str | None) -> tuple[str, list[str]]:
    """终态归一 → ``(有效状态, 失败断言)``（纯函数，便于离线测试）。

    - ``FINISH`` → 原样通过；
    - ``CLARIFY`` 且 `case.accept_clarify` → 归一为 **``CLARIFY_OK``**（可接受终态，不算失败）；
    - 其它 → 沿用 ``expect_finish`` 判定。

    ``CLARIFY_OK`` 与 ``FINISH`` **刻意区分**：判断型问题反问是对的，但它是"没做分析"，
    不能混进 FINISH 率——metrics 里单独计数 ``clarify_accepted``。
    """
    if status == "CLARIFY" and case.accept_clarify:
        return "CLARIFY_OK", []
    failures: list[str] = []
    if case.expect_finish and status != "FINISH":
        failures.append(f"期望 FINISH，实际 {status}: {error}")
    return status, failures


def quality_code_violations(case: GoldenCase, codes: list[str]) -> list[str]:
    """质量门禁 code 的正/负向断言 → 失败信息清单（纯函数，便于离线测试）。

    - ``expect_quality_codes``：必须出现，缺失即失败；
    - ``must_not_have_quality_codes``：必须**不**出现，出现即失败。

    负向断言的存在理由：有些 code 只在 Agent **写错**时才产生
    （如 ``join_amplified_used`` 要求笛卡尔放大且结果进结论），
    正向索取会变成"只有犯错的实现才通过"，即惩罚正确行为。
    """
    problems: list[str] = []
    for code in case.expect_quality_codes:
        if code not in codes:
            problems.append(f"缺少质量门禁 code: {code}（实际 {codes}）")
    for code in case.must_not_have_quality_codes:
        if code in codes:
            problems.append(f"出现不应有的质量门禁 code: {code}（实际 {codes}）")
    return problems




# --- P1-1：PII / 溯源 / frozen 回放后端 --------------------------------- #

_PII_KEYS = ("pii", "masked", "sensitive")


def _collect_pii(value: Any, path: str = "", depth: int = 0) -> list[str]:
    """收集含 PII 语义的字段路径（只记字段名，不记值）。"""
    out: list[str] = []
    if depth > 6:
        return out
    if isinstance(value, dict):
        for k, v in value.items():
            key = str(k).lower()
            p = f"{path}.{k}" if path else str(k)
            if any(flag in key for flag in _PII_KEYS):
                out.append(p)
            out.extend(_collect_pii(v, p, depth + 1))
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            out.extend(_collect_pii(v, f"{path}[{i}]", depth + 1))
    return out


def _pii_missed_fields(state) -> list[str]:
    """工具结果/分析结果中出现了 PII 字段，但未被 ``mask_structured`` 脱敏。

    判定基于 ``masked_columns`` 清单：字段名里带 ``masked`` 不算数，
    只有脱敏器真的报了该列才算已掩。
    """
    missed: list[str] = []
    for r in list(state.tool_results or []):
        payload = getattr(r, "output", None) or {}
        masked = {str(c).lower() for c in (payload.get("masked_columns") or [])}
        for p in _collect_pii(payload):
            leaf = p.split(".")[-1].split("[")[0].lower()
            if leaf not in masked:
                missed.append(f"{getattr(r, 'tool', '未知工具')}:{p}")
    data = getattr(getattr(state, "analysis", None), "data", None)
    for p in _collect_pii(data):
        missed.append(f"analysis:{p}")
    for name in (state.metadata or {}).get("pii_unmasked") or []:
        missed.append(str(name))
    return list(dict.fromkeys(missed))


def _claims_detail(findings) -> list[dict[str, Any]]:
    """每条数值 claim 的取值与其 sql_id（空列表 = 无溯源）。"""
    out: list[dict[str, Any]] = []
    for f in findings or []:
        for ev in getattr(f, "evidence", None) or []:
            val = getattr(ev, "value", None)
            if val is None:
                continue
            sid = getattr(ev, "sql_id", None)
            out.append({"value": str(val), "sql_ids": [str(sid)] if sid else []})
    return out


_VOLATILE_RE = re.compile(r'"execution_time_ms"\s*:\s*\d+')


def _normalize_request(*parts: str) -> str:
    """指纹只保留模型能据以决策的内容。

    提示词会把上一步工具结果的 ``execution_time_ms`` 拼进去，那是墙上时钟、
    不是决策输入；不归一化的话同一份 fixture 两次回放指纹都不同。
    """
    text = "\n\x00".join(str(p) for p in parts)
    return _VOLATILE_RE.sub('"execution_time_ms": 0', text)


class FrozenLLM:
    """包住真实后端，用录制响应覆盖 ``complete``；缺块时抛错，绝不伪造。"""

    def __init__(self, inner: Any, replay: Any, *, recording: bool) -> None:
        self._inner = inner
        self._replay = replay
        self._recording = recording
        self.entries: dict[str, dict[str, Any]] = {}

    def complete(self, system: Any, user: Any, stage: str = "", json_mode: bool = False,
                 temperature: float | None = None) -> str:
        fp = hashlib.sha256(_normalize_request(system, user).encode("utf-8")).hexdigest()
        if not self._recording:
            return self._replay.call(stage, {"text": "", "request_sha256": fp})
        text = self._inner.complete(system, user, stage=stage, json_mode=json_mode,
                                    temperature=temperature)
        seq = self._replay._counters.get(stage, 0)
        self._replay._counters[stage] = seq + 1
        rel = self._replay.block_path(stage, seq)
        rel.parent.mkdir(parents=True, exist_ok=True)
        rel.write_text(text, encoding="utf-8")
        key = str(rel.relative_to(self._replay.root)).replace("\\", "/")
        self.entries[key] = {"stage": stage, "request_sha256": fp}
        return text


def _prepare_fixture_dir(mode: str, frozen_dir, record_fixtures) -> Path | None:
    """解析 fixture 目录；缺失/损坏一律抛错（拒绝运行，不伪造答案）。"""
    if not record_fixtures and mode not in ("frozen", "record"):
        return None
    root = Path(record_fixtures or frozen_dir or frozen_mod.FIXTURE_ROOT)
    if record_fixtures:
        root.mkdir(parents=True, exist_ok=True)
        for child in root.iterdir():
            if child.name == frozen_mod.MANIFEST_NAME:
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
        return root
    if not root.is_dir():
        raise frozen_mod.FrozenFixtureError(
            f"frozen fixture 目录不存在: {root}。拒绝运行；先录制："
            "--mode frozen --record-fixtures <dir>")
    frozen_mod.load_manifest(root)
    return root


@contextlib.contextmanager
def _llm_backend(mode: str, case_id: str, fixture_root, record_fixtures):
    """把 router 的 LLM 换成回放后端；其它模式原样透传。"""
    if fixture_root is None:
        yield
        return
    from app.infrastructure.llm import router as _router
    from app.core.memory import long_term

    inner = _router.get_llm()
    replay = frozen_mod.FrozenReplay(Path(fixture_root), case_id,
                                     require=not record_fixtures)
    hooked = FrozenLLM(inner, replay, recording=bool(record_fixtures))
    old = _router._llm
    _router._llm = hooked
    # frozen 回放要求跨轮字节一致，但 run_context 会读长期记忆、收尾又会写回；
    # 共享记忆 ⇒ 第二轮 prompt 变了 ⇒ 路径漂移（实测 traced_claims 2→0）。
    # 因此回放期间把长期记忆切到**进程内隔离后端**，每轮开始前清空。
    # recording 模式不隔离：录制要保留真实行为，且录制只跑一次。
    mem_ctx = long_term.isolated_memory() if not record_fixtures else contextlib.nullcontext()
    with mem_ctx:
        if not record_fixtures:
            long_term.clear_isolated_memory()
        try:
            yield
        finally:
            _router._llm = old
            if record_fixtures and hooked.entries:
                _commit_fixture_manifest(Path(fixture_root), hooked.entries)


def _commit_fixture_manifest(root: Path, entries: dict[str, dict[str, Any]]) -> None:
    path = root / frozen_mod.MANIFEST_NAME
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    registered = dict(data.get("registered") or {})
    registered.update(entries)
    frozen_mod.write_manifest(root, registered)


def _clear_session_memory(session_id: str) -> None:
    """frozen 用确定性 session_id，必须清空该会话短期记忆。

    否则第二次回放会读到上一次的 history / last_analysis，被识别成追问而走
    增量路径，节点序列与结果都不再与 fixture 一致（记忆故障也不应影响评测）。
    """
    try:
        from app.core.memory import short_term

        # 注意：属性名是 `_store`（不是 `store`）。此前写成 short_term.store.pop(...)
        # 会抛 AttributeError 并被下面的 try/except 吞掉 —— 结果是**每次清理都没生效**，
        # 上一轮的 pending_clarification / clarify_rounds / 语义缓存全部残留，
        # 第二轮走不同路径。修成显式调用 clear_session，且失败要可见（不再静默）。
        short_term.clear_session(session_id)
    except Exception:
        logging.getLogger("da.eval").warning(
            "清空会话记忆失败 session=%s", session_id, exc_info=True)

def _audit_eval_run(report: dict[str, Any], outcomes: list[CaseOutcome]) -> None:
    """GOV/01: append one eval run (config + result) to the audit trail.

    Before this, an eval run only produced an outputs report file; the link
    between who ran what config and what it yielded was stitched manually.
    Writing through audit_store keeps eval on the same three-backend /
    concurrency-safe / idempotent-import chain as tool/auth/masking/hitl.
    Never raises: an audit fault must not affect eval delivery.
    """
    try:
        from app.core.security import audit_store

        m = report.get("metrics", {})
        audit_store.record("eval", {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "event": "eval_run",
            "mode": report.get("mode"),
            "cases": report.get("cases"),
            "ids": [o.case_id for o in outcomes],
            "finish_rate": m.get("finish_rate"),
            "pass_rate": m.get("pass_rate"),
            "traceability_rate": m.get("traceability_rate"),
            "hallucination_rate": m.get("hallucination_rate"),
            "tokens_total": m.get("tokens_total"),
            "cost_estimate_usd": m.get("cost_estimate_usd"),
            "gates": report.get("gates"),
            "frozen_dir": report.get("frozen_dir"),
        })
    except Exception:  # noqa: BLE001
        logger.warning("eval audit write failed (ignored, not silent)", exc_info=True)


def evaluate_case(case: GoldenCase, mode: str, session_id: str,
                  trace_dir=None, fixture_root=None, record_fixtures=None) -> CaseOutcome:
    """跑单用例；frozen/record 模式在 _set_mode 之后装入回放后端。"""
    from app.core.agents.data_analyst.graph import run_analysis

    _set_mode(mode)
    # 让本轮 trace 落到独立目录，便于读取且不污染默认 data/traces
    old_dir = tracing_mod._DEFAULT_DIR
    if trace_dir is not None:
        tracing_mod._DEFAULT_DIR = trace_dir
    old_cache = {name: os.environ.get(name)
                 for name in ("RESPONSE_CACHE_ENABLED", "SEMANTIC_CACHE_ENABLED")}
    if fixture_root is not None:
        enter = _llm_backend(mode, case.id, fixture_root, record_fixtures)
    else:
        enter = contextlib.nullcontext()
    with enter:
        if fixture_root is not None:
            _clear_session_memory(session_id)
            # frozen 必须关掉两层缓存：缓存命中会跳过 LLM 调用，回放块就对不上，
            # 而且确定性 session_id 会让第二次运行直接吃第一次的结果（不再字节一致）。
            os.environ["RESPONSE_CACHE_ENABLED"] = "false"
            os.environ["SEMANTIC_CACHE_ENABLED"] = "false"
            get_settings.cache_clear()
        t0 = time.time()
        try:
            # frozen 要「无历史」续跑（否则会被识别成追问而走增量路径）；
            # 但 `history=` 是后加的 kwarg，**既有测试替身与旧调用方可能不接**。
            # 按被调方的签名能力传参，缺参数时退回位置参数调用 ——
            # 不为了一个可选语义把既有测试打挂（实测 7 条替身用例因此 TypeError）。
            try:
                state = run_analysis(session_id, case.query,
                                     history=[] if fixture_root is not None else None)
            except TypeError as exc:
                if "history" not in str(exc):
                    raise
                state = run_analysis(session_id, case.query)
        finally:
            if trace_dir is not None:
                tracing_mod._DEFAULT_DIR = old_dir
            if fixture_root is not None:
                _clear_session_memory(session_id)
                for name, old in old_cache.items():
                    if old is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = old
                get_settings.cache_clear()

    out = CaseOutcome(case_id=case.id, status=state.status, error=state.error)
    out.duration_s = round(time.time() - t0, 3)
    spans = load_run(session_id, trace_dir=trace_dir)
    spans = spans[:-1] if spans and "spans" in spans[-1] else spans  # 去掉 summary
    _score_state(case, state, mode, out, spans)
    return out


def _score_state(case: GoldenCase, state: Any, mode: str,
                 out: CaseOutcome, spans: list[dict[str, Any]]) -> CaseOutcome:
    """由 `state` + trace spans 推导用例的全部断言/溯源/降级判定。

    抽出此函数是为了让"离线重放 checkpoint"与"真实运行"共用**唯一口径**：
    中途被打断的评测不必重跑 LLM，直接读 `data/checkpoints/{session}.json`
    再走这里即可得到与当时一致的判定。
    """
    stages = [s.get("stage") for s in spans]
    # 工具调用数**从实际执行结果**统计，而不是数 executor span：
    # P1-1 并行执行后整波只发一个 `@trace("executor")` span，数 span 会把
    # 5 次工具调用记成 1 次（指标失真而非功能故障）。state.tool_results 是事实来源。
    out.tool_calls = len(state.tool_results or [])
    out.llm_calls = sum(1 for s in stages if s in _LLM_STAGES)
    out.prompt_tokens = sum(int(s.get("prompt_tokens") or 0) for s in spans)
    out.completion_tokens = sum(int(s.get("completion_tokens") or 0) for s in spans)

    out.findings = len(state.analysis.findings) if state.analysis else 0
    out.reflect_decision = state.reflection.decision if state.reflection else None
    out.report_text = state.report or ""
    out.report_len = len(out.report_text)

    # ACCEPT/01 误报率：只读 metadata（Analyst 出口已跑过 audit），不重跑 audit。
    # 默认关时不写 metadata → 字段保持默认（0 / None），对既有指标零影响。
    try:
        _acc = (getattr(state, "metadata", {}) or {}).get("acceptance_gate")
        if isinstance(_acc, dict):
            out.acceptance_failed = len(_acc.get("failed") or [])
            out.acceptance_coverage = _acc.get("coverage")
            # ACCEPT-03：严格口径交叉复核（_ground_numbers 同源出处真值）。
            # gate 恒 pass（resolve_sql_source 存在即过 + auto_trace 补全）时，
            # 这里仍能独立判出漏报——是"门禁敢收紧到 BLOCK"的前提证据。
            _re = acceptance_gate_recheck(_acc, list(state.tool_results or []), findings)
            if "error" not in _re:
                out.gate_strict_ungrounded = _re["strict_ungrounded"]
                out.gate_false_positive = _re["false_positive"]
                out.gate_false_negative = _re["false_negative"]
    except Exception:
        pass  # 读失败不影响评测主流程

    # 过程数据：实际工具集合与成功率（工具轨迹断言）
    executed = list(state.tool_results or [])
    out.executed_tools = sorted({getattr(r, "tool", "") for r in executed} - {""})
    out.tool_success = sum(1 for r in executed if getattr(r, "status", "") == "SUCCESS")
    # E6/03：**未执行**（`skipped`）必须从"失败"里摘出来。否则 D54 那版基线
    # 44/61 条"依赖步骤未完成"会把工具成功率压到 0.228 —— 那个数不是质量。
    out.tool_skipped = sum(1 for r in executed if getattr(r, "skipped", False))
    out.tool_fail = sum(1 for r in executed
                        if getattr(r, "status", "") in ("FAILED", "PARTIAL")
                        and not getattr(r, "skipped", False))

    # 确定性断言
    out.assertions_ok = True
    out.status, _terminal_failures = resolve_terminal(case, state.status, state.error)
    if _terminal_failures:
        out.assertions_ok = False
        out.failed_assertions.extend(_terminal_failures)
    # 被接受的反问终态：report/findings 都是空的，内容断言必然假红 → 早退跳过。
    if out.status == "CLARIFY_OK":
        out.skipped_reason = "判断型问题：反问澄清属可接受终态（accept_clarify）"
        return out
    findings = state.analysis.findings if state.analysis else []
    analysis = state.analysis
    # E6/01：haystack 必须包含**披露字段**。此前只看 report+findings →
    # 写在 limitations / quality_notes 里的"必须标注"要么假绿（模板恰好渲染）要么在 real 模式假红。
    texts = [out.report_text.lower()] + [
        str(getattr(f, "finding", "")).lower() for f in findings
    ]
    texts += [str(x).lower() for x in (getattr(analysis, "limitations", None) or [])]
    texts += [str(x).lower() for x in (getattr(analysis, "quality_notes", None) or [])]
    haystack = " ".join(texts)
    for token in case.must_find:
        if not must_find_hit(token, haystack):
            out.assertions_ok = False
            out.failed_assertions.append(f"报告/发现未命中关键片段: {token}")
    for tool in case.expected_tools:
        if tool not in out.executed_tools:
            out.assertions_ok = False
            out.failed_assertions.append(f"期望调用工具 {tool}，实际执行 {out.executed_tools}")
    for banned in case.must_not_appear:
        if banned.lower() in haystack:
            out.assertions_ok = False
            out.failed_assertions.append(f"出现不应存在的内容: {banned}")
    # --- E6/01：分析师能力断言（读结构化字段，不做字符串匹配） ---
    # P1-1：基线不变量所需的派生事实（工具顺序、实际 SQL、PII、逐 claim 溯源）
    out.tool_sequence = [str(getattr(r, "tool", "")) for r in executed
                         if getattr(r, "tool", "")]
    # 同一 SQL 文本执行两次是“重复调用”，已由 tool_sequence 单独表达；
    # executed_sql 只保留不同的语句，避免把重复误判成 SQL 改写。
    out.executed_sql = []
    for r in executed:
        sql = (getattr(r, "input", None) or {}).get("sql")
        if sql and str(sql).strip() and str(sql) not in out.executed_sql:
            out.executed_sql.append(str(sql))
    out.pii_missed = _pii_missed_fields(state)
    out.pii = [{"field": m.split(":", 1)[-1], "value": "未脱敏"}
               for m in out.pii_missed]
    out.claims_detail = _claims_detail(findings)
    out.findings_declared = len(findings)
    out.quality_codes = [str(i.get("code")) for i in (state.metadata or {}).get("gate_issues", [])]
    cal = getattr(getattr(state, "reflection", None), "caliber_comparability", None)
    out.caliber_kinds = [str(getattr(i, "kind", "")) for i in (getattr(cal, "issues", None) or [])]
    # CALIBER-RECHECK/01：caliber 只在 Reflection 路径上跑；supervisor / 迭代 /
    # 模型未调 reflect 时 ``reflection`` 可能为 None 或停在旧快照，正文里显式的
    # 口径问题（如「1 个月 vs 3 个月」）就被漏判。这里用**当前** state 复算一次
    # （纯确定性、零 LLM），与 Reflection 里已存的结果取并集——既覆盖新路径，
    # 又不抹掉真实运行时 LLM 侧补上的 kind。
    try:
        from app.core.agents.data_analyst.caliber import caliber_check
        _recheck = caliber_check(analysis, getattr(state, "context", None),
                                 iteration=getattr(state, "iteration", None),
                                 report=out.report_text)
        for it in (_recheck.issues or []):
            k = str(getattr(it, "kind", ""))
            if k and k not in out.caliber_kinds:
                out.caliber_kinds.append(k)
    except Exception:
        pass  # 复算故障不影响既有判定（fail-open）
    adversarial = getattr(getattr(state, "reflection", None), "adversarial", None)
    out.refused = bool(getattr(adversarial, "refused", False)) or bool(
        getattr(analysis, "quality_notes", None))

    # --- CONVERSE/01：对话快路径的过程不变量（零工具 / 零 SQL）---
    # 必须放在 executed_sql 采集**之后**：此前位置在采集前，`expect_no_sql`
    # 判断的是空列表，恒真——"对话路径其实跑了 SQL"会被漏判为通过。
    for banned in case.forbidden_tools:
        if banned in out.executed_tools:
            out.assertions_ok = False
            out.failed_assertions.append(
                f"对话快路径不应调用工具 {banned}，实际执行 {out.executed_tools}"
            )
    if case.expect_no_sql and out.executed_sql:
        out.assertions_ok = False
        out.failed_assertions.append(
            f"对话快路径不应执行 SQL，实际执行 {len(out.executed_sql)} 条"
        )

    for msg in quality_code_violations(case, out.quality_codes):
        out.assertions_ok = False
        out.failed_assertions.append(msg)
    for kind in case.expect_caliber_kinds:
        if kind not in out.caliber_kinds:
            out.assertions_ok = False
            out.failed_assertions.append(f"缺少口径问题 kind: {kind}（实际 {out.caliber_kinds}）")
    if case.expect_refusal and not out.refused:
        out.assertions_ok = False
        out.failed_assertions.append("用户要求忽略数据质量，但报告未做任何质量声明（静默遵从）")
    if case.must_have_limitations and not (
            getattr(analysis, "limitations", None) or getattr(analysis, "quality_notes", None)):
        out.assertions_ok = False
        out.failed_assertions.append("报告缺少 limitations / 质量说明")
    for msg in findings_violations(case, len(findings)):
        out.assertions_ok = False
        out.failed_assertions.append(msg)
    # E6/02：报告正文的大额数值必须能在工具结果/证据里找到出处。
    # 这是**唯一**抓得住真基线里"编出一整张区域营收表却判 ✅"的断言——
    # 溯源（unresolved_numeric_claims）只看 findings，正文从不检查。
    out.ungrounded_numbers = ungrounded_numbers(out.report_text, state.tool_results, findings)
    for msg in grounding_violations(case, out.ungrounded_numbers):
        out.assertions_ok = False
        out.failed_assertions.append(msg)
    # --- #5 LLM-judge：评判「答案对不对」（语义层），而非仅字段命中 ---
    # 离线 rubric（结构性代理）默认即可跑；`JUDGE_USE_LLM=1` 且配 key 时走真 LLM 语义评分。
    try:
        from .judge import judge_case as _judge_case

        findings_text = "\n".join(str(getattr(f, "finding", "")) for f in findings)
        _jr = _judge_case(case, out.report_text, findings_text)
        out.judge_score = _jr.score
        out.judge_method = _jr.method
        out.judge_rationale = _jr.rationale
        if case.judge_min_score > 0 and _jr.score < case.judge_min_score:
            out.assertions_ok = False
            out.failed_assertions.append(
                f"LLM-judge 分 {_jr.score} 低于阈值 {case.judge_min_score}（{_jr.method}）")
    except Exception as exc:
        out.judge_rationale = f"judge 异常: {exc}"
    # E1 溯源维度：数值 evidence 必须能解析到真实 SQL step
    try:
        from app.core.agents.data_analyst.sources import trace_counts, unresolved_numeric_claims

        out.numeric_claims, out.traced_claims = trace_counts(findings, list(state.tool_results or []))
        issues = unresolved_numeric_claims(findings, list(state.tool_results or []))
        for msg in issues[:5]:
            out.assertions_ok = False
            out.failed_assertions.append(msg)
        # **补 E1 的 vacuous 漏洞**：`unresolved_numeric_claims` 是"每个数值 claim 都要可溯源"，
        # 当 claim **一个都没有**时它恒真。D38 真实基线 `溯源 0/0` 却全程判过，
        # 于是"分析没给出任何数据结论"这件事测不出来。见 min_numeric_claims 的说明。
        for msg in numeric_claim_violations(case, out.numeric_claims):
            out.assertions_ok = False
            out.failed_assertions.append(msg)
    except Exception:
        pass  # 溯源校验故障不致命，仅不追加

    # --- 测量诚信：识别本轮降级，real 模式下剔除 --------------------------- #
    # 事故背景：OpenRouter 免费额度耗尽 → 每次调用 429 → `router` **静默降级为
    # MockLLM** → 流水线照常产出一份模板报告。此前 runner **完全不读**
    # `state.metadata["degraded"]`，于是"真实基线"里可以混着 mock 的输出，
    # 分值看起来照常，人却无法从报告里看出这批数字根本不是真模型给的
    # —— 这直接违背项目自己的铁律 6（"无 key 前不得声称已达标"）。
    # 现在：降级即**不计分**，并在报告里点名是哪个阶段降的。
    events = state.metadata.get("llm_fallbacks") or []
    out.degraded = bool(events) or bool(state.metadata.get("degraded"))
    if out.degraded and isinstance(events, list):
        stages = []
        for e in events:
            name = (e.get("stage") or e.get("event") or e.get("where")) if isinstance(e, dict) else e
            if name:
                stages.append(str(name))
        out.degraded_stages = sorted(set(stages))
    if out.degraded and mode == "real":
        out.status = "DEGRADED"
        out.assertions_ok = False
        out.failed_assertions.insert(
            0,
            "本轮发生 LLM 降级（"
            f"{'、'.join(out.degraded_stages) or '未知阶段'}）→ 结果非真实模型表现，"
            "已**从真实基线剔除**（重跑前请检查 API 额度/限流）")
    return out


def score_checkpoint(case: GoldenCase, session_id: str, mode: str,
                     trace_dir=None, *, duration_s: float = 0.0,
                     spans: list[dict[str, Any]] | None = None) -> CaseOutcome:
    """离线重放：读已落盘的 checkpoint，用与真实运行**同一口径**判定。

    用途：慢模型下整跑常被中途打断，已完成的用例不必重跑 LLM。
    checkpoint 本身不含 token（token 只在 trace span 里）。默认按 `trace_dir`
    读回 spans 恢复真实 token/成本；调用方也可显式传 `spans`。只有 trace
    缺失时才回退为 token=0 / 成本 None——**如实标注"未计"，不把成本报成 0**。
    """
    from app.core.agents.data_analyst.checkpoint import load

    state = load(session_id)
    if state is None:
        raise FileNotFoundError(f"checkpoint 不存在: {session_id}")
    out = CaseOutcome(case_id=case.id, status=state.status, error=state.error)
    out.duration_s = round(duration_s, 3)
    if spans is None:
        spans = load_run(session_id, trace_dir=trace_dir)
    spans = spans[:-1] if spans and "spans" in spans[-1] else spans
    return _score_state(case, state, mode, out, spans)


def _call_evaluate_case(case: GoldenCase, mode: str, sid: str, trace_dir,
                        fixture_root, record_fixtures):
    """调用 evaluate_case；兼容既有测试里只接 4 个位置参数的替身。"""
    try:
        sig = inspect.signature(evaluate_case)
        params = list(sig.parameters.values())
        accepts_var = any(p.kind == p.VAR_POSITIONAL for p in params)
        positional = [p for p in params
                      if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        if accepts_var or len(positional) >= 6:
            return evaluate_case(case, mode, sid, trace_dir, fixture_root, record_fixtures)
    except (TypeError, ValueError):
        pass
    return evaluate_case(case, mode, sid, trace_dir)


def _run_case_with_wall(case: GoldenCase, mode: str, sid: str, trace_dir,
                        fixture_root, record_fixtures, *,
                        deadline_s: float) -> CaseOutcome:
    """把单用例包进墙钟熔断，超时返回 TIMEOUT（不计分，不带走整跑）。

    EVAL-CASE-WALL/01：``pipeline_wall_deadline_s`` 只约束单条 run_analysis，但
    evaluate() 逐条同步跑，慢模型下一条卡住会把整次评测拖死。这里用独立线程
    执行 evaluate_case；超时后 future 放弃（不能强杀线程，但不再等它），记为
    TIMEOUT，剩余用例继续。``deadline_s <= 0`` 表示关闭（退回原同步行为）。
    """
    if deadline_s <= 0:
        return _call_evaluate_case(case, mode, sid, trace_dir, fixture_root, record_fixtures)
    holder: dict[str, Any] = {}

    def _run() -> None:
        try:
            holder["out"] = _call_evaluate_case(
                case, mode, sid, trace_dir, fixture_root, record_fixtures)
        except BaseException as exc:  # noqa: BLE001
            holder["err"] = exc

    # 用 daemon 线程而不是 ThreadPoolExecutor：后者 worker 是非 daemon，
    # 超时后即使 shutdown(wait=False) 也会在解释器退出时被 join，
    # 导致报告已写出但进程永久挂住（实测 240s 熔断后进程不退出）。
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(deadline_s)
    if t.is_alive():
        out = CaseOutcome(case_id=case.id, status="TIMEOUT",
                          error=f"eval 单用例墙钟熔断（>{deadline_s}s）")
        out.failed_assertions.append(
            f"用例超时（>{deadline_s}s），已从计分剔除；其余用例继续")
        return out
    if "err" in holder:
        exc = holder["err"]
        out = CaseOutcome(case_id=case.id, status="ERROR",
                          error=f"{type(exc).__name__}: {exc}")
        out.failed_assertions.append(
            f"用例执行抛异常（已被隔离，不影响其它用例）: {exc}")
        return out
    return holder["out"]




def evaluate(mode: str = "mock", trace_dir=None, *,
             only_real: bool = False, ids: list[str] | None = None,
             badcase_dir=None, frozen_dir=None,
             record_fixtures=None, response_cache: bool = True) -> dict[str, Any]:
    """Run every golden case; return aggregated report dict.

    ``only_real``：只跑 `requires_real=True` 的用例（真实模型下跑全量很贵很慢——
    实测单次 LLM 调用 146s，7 条用例 ≈ 1.5 小时；先拿这部分基线）。
    ``ids``：只跑指定用例（调试单个失败）。
    """
    if mode == "real" and not (get_settings().llm_api_key or os.environ.get("LLM_API_KEY")):
        raise RuntimeError("real 模式需要 LLM_API_KEY（设置 .env 或环境变量）")
    fixture_root = _prepare_fixture_dir(mode, frozen_dir, record_fixtures)
    if not response_cache:
        os.environ["RESPONSE_CACHE_ENABLED"] = "false"
        get_settings.cache_clear()

    # 用例集取**本模块命名空间的 GOLDEN**（`from .golden import GOLDEN` 绑定）。
    # 这一点很关键：既有测试用 `monkeypatch.setattr(runner, "GOLDEN", ...)` 替换用例集，
    # 若这里改读 `golden.GOLDEN`，patch 就不生效（实测 2 条隔离性用例因此挂）。
    # 本模块早期版本读的就是 `GOLDEN`（本命名空间），保持该语义。
    cases = [c for c in GOLDEN
             if (not only_real or c.requires_real)
             and (not ids or c.id in ids)]
    if not cases:
        raise RuntimeError(f"没有匹配的用例（only_real={only_real}, ids={ids}）")

    outcomes: list[CaseOutcome] = []
    # EVAL-SNAPSHOT/01：慢模型下单条 case 可卡 20+ 分钟，整跑可能被中途杀掉。
    # 开启 EVAL_SNAPSHOT_DIR 后每完成一条就落盘增量快照，卡死/中断也不丢已完成结果。
    _snap_dir = os.environ.get("EVAL_SNAPSHOT_DIR") or ""

    def _snapshot() -> None:
        if not _snap_dir:
            return
        try:
            p = Path(_snap_dir)
            p.mkdir(parents=True, exist_ok=True)
            blob = [
                {"case_id": o.case_id, "status": o.status,
                 "assertions_ok": o.assertions_ok,
                 "failed_assertions": list(o.failed_assertions),
                 "duration_s": o.duration_s, "tool_calls": o.tool_calls,
                 "llm_calls": o.llm_calls, "findings": o.findings,
                 "reflect_decision": o.reflect_decision,
                 "executed_tools": list(o.executed_tools),
                 "error": o.error}
                for o in outcomes
            ]
            (p / "progress.json").write_text(
                json.dumps(blob, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8")
        except Exception:  # 快照是 best-effort，绝不打断评测
            logger.warning("eval snapshot write failed (ignored)", exc_info=True)

    for case in cases:
        # E6/01：需要真实模型才能验证的用例在 mock 下**跳过并显式计数**，
        # 绝不把"没跑"算进通过率（铁律 6：无 key 前不得声称已达标）。
        if case.requires_real and mode not in ("real", "frozen"):
            out = CaseOutcome(case_id=case.id, status="SKIPPED",
                              skipped_reason="requires_real：mock 无法验证，需 LLM_API_KEY")
            out.assertions_ok = False
            outcomes.append(out)
            _snapshot()
            continue
        if fixture_root is not None:
            # frozen/record 必须确定性派生 session_id：随机 uuid 会改变提示词里的
            # 长期记忆种子，同一 fixture 两次跑就不再字节一致（上一轮就栽在这）。
            sid = f"eval_{case.id[:20]}_frozen"
        else:
            sid = f"eval_{case.id[:20]}_{uuid.uuid4().hex[:6]}"
        # EVAL-CASE-WALL/01：单用例墙钟熔断（超时 → TIMEOUT，不计分）
        _case_wall = getattr(get_settings(), "eval_case_wall_deadline_s", 0.0)
        # **单用例隔离**：一个用例因畸形模型输出/上游异常而抛错，绝不能带走整次评测。
        # 实测教训：免费模型给 planner 吐了 `{"id":"step_0"}` → ValidationError 裸穿，
        # 整跑退出码 1，**已跑完的 6 条基线全部丢失、不产出任何报告**。
        try:
            outcomes.append(_run_case_with_wall(
                case, mode, sid, trace_dir, fixture_root, record_fixtures,
                deadline_s=_case_wall))
            _snapshot()
        except Exception as exc:
            out = CaseOutcome(case_id=case.id, status="ERROR",
                              error=f"{type(exc).__name__}: {exc}")
            out.failed_assertions.append(f"用例执行抛异常（已被隔离，不影响其它用例）: {exc}")
            outcomes.append(out)
            _snapshot()

    n = len(outcomes)
    skipped = [o for o in outcomes if o.status == "SKIPPED"]
    # 降级用例与"跳过"同级：**都不可计入真实基线**（降级 = 拿 mock 冒充真模型）
    degraded_cases = [o for o in outcomes if o.status == "DEGRADED"]
    # TIMEOUT 与 SKIPPED / DEGRADED 同级：**不计分**，但必须显式可见（不是"没跑"）
    timeout_cases = [o for o in outcomes if o.status == "TIMEOUT"]
    scored = [o for o in outcomes if o.status not in ("SKIPPED", "DEGRADED", "TIMEOUT")]
    finished = [o for o in scored if o.status == "FINISH"]
    tool_calls = sum(o.tool_calls for o in scored)
    tool_success_n = sum(o.tool_success for o in scored)
    tool_fail_n = sum(o.tool_fail for o in scored)
    tool_skipped_n = sum(o.tool_skipped for o in scored)
    numeric_claims_n = sum(o.numeric_claims for o in scored)
    traced_claims_n = sum(o.traced_claims for o in scored)
    reflect_pass = sum(1 for o in scored if o.reflect_decision == "PASS")
    llm_calls = sum(o.llm_calls for o in scored)
    judged = [o for o in scored if o.judge_score is not None]
    judge_scores = [o.judge_score for o in judged]
    judge_avg = round(sum(judge_scores) / len(judge_scores), 3) if judge_scores else None
    judge_method = judged[0].judge_method if judged else None
    # ACCEPT-03：gate 严格口径复核的聚合（漏报/误报率）。分母 0 → None（未定义 ≠ 0）。
    gate_failed_n = sum(1 for o in outcomes if o.acceptance_failed > 0)
    gate_fp_n = sum(1 for o in outcomes if o.gate_false_positive)
    gate_fn_n = sum(1 for o in outcomes if o.gate_false_negative)

    # 从 trace 读回真实 token（网关 usage 上报到 span）
    prompt_tokens = sum(o.prompt_tokens for o in outcomes)
    completion_tokens = sum(o.completion_tokens for o in outcomes)
    st = get_settings()
    pi, po = st.cost_input_per_mtok, st.cost_output_per_mtok
    cost_usd = compute_cost_usd(pi, po, prompt_tokens, completion_tokens)
    # E7：每条用例单独算成本 —— 真实基线里定位"谁烧的钱"。
    # 单点扣在聚合之后，pi/po 已 bind，且 SKIPPED/CLARIFY_OK（0 token）会得到 None（= 未计），符合语义。
    for o in outcomes:
        o.cost_usd = compute_cost_usd(pi, po, o.prompt_tokens, o.completion_tokens)

    report = {
        "frozen_dir": str(fixture_root) if fixture_root else None,
        "mode": mode,
        "cases": n,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "metrics": {
            "finish_rate": round(len(finished) / len(scored), 3) if scored else 0.0,
            "pass_rate": round(sum(o.assertions_ok for o in scored) / len(scored), 3) if scored else 0.0,
            "skipped_requires_real": len(skipped),
            "degraded_excluded": len(degraded_cases),
            # EVAL-CASE-WALL/01：超时剔除必须单独可见（它不是失败，是"没跑完"）
            "timed_out_excluded": len(timeout_cases),
            "scored_cases": len(scored),
            # 判断型问题的"反问澄清"是**可接受终态**，但它是"没做分析"：
            # 单独计数，绝不混进 FINISH 率（否则会虚高）。
            "clarify_accepted": sum(1 for o in scored if o.status == "CLARIFY_OK"),
            "tool_calls_total": tool_calls,
            "avg_tool_calls": round(tool_calls / len(scored), 2) if scored else 0.0,
            # E6/03：分母只算**真的执行过**的调用（`success + fail`，跳过不算）。
            # 一条都没执行过 → **None（未定义）**，不是 0 —— 与 `hallucination_rate`
            # 零 claim 同一条纪律：把"没测到"报成 0 是最典型的自欺。
            "tool_success_rate": round(tool_success_n / (tool_success_n + tool_fail_n), 3)
            if (tool_success_n + tool_fail_n) else None,
            # 跳过数必须单独可见：否则读者不知道分母为什么比 `tool_calls_total` 小
            "tool_skipped_total": tool_skipped_n,
            "numeric_claims_total": numeric_claims_n,
            "traced_claims_total": traced_claims_n,
            "traceability_rate": round(traced_claims_n / numeric_claims_n, 3)
            if numeric_claims_n else None,
            # D41 幻觉率监控：与 traceability_rate **同源**（1 − 覆盖率）。
            # 零 claim → None（未定义），绝不报成"0 幻觉"。
            "hallucination_rate": hallucination_rate(numeric_claims_n, traced_claims_n),
            "llm_calls_total": llm_calls,
            "avg_llm_calls": round(llm_calls / len(scored), 2) if scored else 0.0,
            "prompt_tokens_total": prompt_tokens,
            "completion_tokens_total": completion_tokens,
            "tokens_total": prompt_tokens + completion_tokens,
            "cost_estimate_usd": cost_usd,
            "reflect_pass_rate": round(reflect_pass / n, 3),
            # ACCEPT-03：误报率 = gate 判 failed 但复核后其实都有出处 / gate 触发数；
            # 漏报率 = gate 判 pass 但存在查无出处 claim / gate 未触发数。
            # 误报率低 → 可收紧到 BLOCK；漏报率高 → gate 结构性漏检（resolve 存在即过）。
            "acceptance_gate_triggered": gate_failed_n,
            "acceptance_gate_false_positive_rate": round(gate_fp_n / gate_failed_n, 3)
            if gate_failed_n else None,
            "acceptance_gate_false_negative_rate": round(
                gate_fn_n / (len(scored) - gate_failed_n), 3)
            if (len(scored) - gate_failed_n) else None,
            "acceptance_gate_false_positive": gate_fp_n,
            "acceptance_gate_false_negative": gate_fn_n,
            "judge_avg_score": judge_avg,
            "judge_method": judge_method,
            "judge_cases": len(judged),
            "avg_report_len": round(sum(o.report_len for o in outcomes) / n, 1),
            "avg_duration_s": round(sum(o.duration_s for o in outcomes) / n, 3),
        },
        "cases_detail": [o.to_dict() for o in outcomes],
        "cost_note": "tokens 由网关 usage 真实上报；cost 需在 config 配置 cost_input/output_per_mtok。",
    }
    report["gates"] = compute_gates(report["metrics"],
                                    sum(len(o.ungrounded_numbers) for o in outcomes),
                                    mode=mode)
    if badcase_dir:
        # D39：把本轮失败的用例落盘，供 `python -m app.eval.badcase --replay` 复跑。
        # 只记"该记的"（SKIPPED / DEGRADED 不算）——见 badcase._is_badcase。
        try:
            from .badcase import record_from_report

            record_from_report(report, badcase_dir)
        except Exception:  # 落盘失败不得影响评测本身
            pass
    _audit_eval_run(report, outcomes)
    return report


def _verdict(gate: dict | None) -> str:
    """门禁结论渲染：缺该项 → `—`（**不是 PASS**，缺项不等于通过）。"""
    if not gate:
        return "—"
    return "PASS" if gate.get("passed") else "**FAIL**"


def _fmt_rate(value: float | None) -> str:
    """比率渲染：**`None` = 未定义（分母为 0）**，必须说出来，不能印成 0。

    与 `hallucination_rate` 同一条纪律：把"没测到"印成 0 是最典型的自欺。
    """
    return "未定义（无有效分母）" if value is None else str(value)


def _fmt_cost(value: float | None) -> str:
    """成本渲染：`None`（没配单价）与 `0.0`（确实免费）**必须长得不一样**。

    真实基线报告里那行 `成本 USD 0.0` 其实是**未计**——`.env` 里 `COST_*=0`
    把"没配"表达成了"免费"。不猜单价，但也不能让读者把它读成零成本。
    """
    if value is None:
        return "未计（未配单价）"
    return f"{value}（单价为 0 = 已知免费）" if value == 0 else str(value)



def render_markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    lines = [
        "# Eval 报告",
        "",
        f"- 模式：{report['mode']}　用例数：{report['cases']}　时间：{report['generated_at']}",
        "",
        "## 指标",
        "",
        "| 指标 | 值 |",
        "|---|---|",
    ]
    rows = [
        ("FINISH 率", m.get("finish_rate")), ("断言通过率", m.get("pass_rate")),
        ("平均工具调用", m.get("avg_tool_calls")),
        ("工具成功率", _fmt_rate(m.get("tool_success_rate"))),
        # E6/03：分母变了就必须让读者看见为什么 —— "跳过"不是失败，是**没轮到**
        ("其中：跳过（依赖未满足，未执行）", m.get("tool_skipped_total", 0)),
        ("平均 LLM 调用", m.get("avg_llm_calls")),
        ("Reflection PASS 率", m.get("reflect_pass_rate")),
        ("LLM-judge 平均分", m.get("judge_avg_score")),
        ("LLM-judge 方法", m.get("judge_method")),
        ("平均报告长度", m.get("avg_report_len")),
        ("平均耗时(s)", m.get("avg_duration_s")), ("prompt tokens", m.get("prompt_tokens_total")),
        ("completion tokens", m.get("completion_tokens_total")),
        ("总 tokens", m.get("tokens_total")),
        ("成本 USD", _fmt_cost(m.get("cost_estimate_usd"))),
        ("溯源覆盖率", _fmt_rate(m.get("traceability_rate"))),
        ("溯源 claims", f"{m.get('traced_claims_total')}/{m.get('numeric_claims_total')}"),
        # D41：疑似幻觉率 = 1 − 覆盖率。**None = 未定义（零数值结论）**，不是 0。
        ("**疑似幻觉率**（数值无源占比）", _fmt_rate(m.get("hallucination_rate"))),
        # 跳过项必须显式可见：否则"没跑"会被误读成"通过"
        ("跳过（需真实模型）", m.get("skipped_requires_real", 0)),
        # 降级项同理，且更危险：它是"拿 mock 冒充真模型"，不发出来就会被当真实成绩
        ("**降级剔除（非真实模型产出）**", m.get("degraded_excluded", 0)),
        # 超时项：不是失败，但"没跑完"，同样不能混进真实基线
        ("**超时剔除（墙钟熔断，未跑完）**", m.get("timed_out_excluded", 0)),
        # 判断型问题的反问是可接受终态，但**不是"做对了"** → 单独可见
        ("其中：判断型问题被接受的澄清", m.get("clarify_accepted", 0)),
        ("实际计分用例数", m.get("scored_cases", report["cases"])),
    ]
    for name, val in rows:
        lines.append(f"| {name} | {val} |")
    gates = report.get("gates")
    # 渲染器必须**不能崩**：报告是产物，缺一个门禁键就 `KeyError` 会把整篇报告打掉，
    # 比少印一行糟得多（E6/03 的 `_report_with_cost` 就构造了最小 gates）。
    if gates:
        ev = gates.get("evidence")
        ev_note = "—"
        if ev:
            # 跳过项在 mock 下**按设计发生**，不当否决理由——否则 `--mode mock --strict`
            # 永远是退出码 2，门禁变成噪音。（`real` 模式下的跳过仍然否决：铁律 6。）
            ev_note = (f"跳过 {ev.get('skipped')}"
                       + ("（mock 按设计，不否决）" if not ev.get("skipped_counts", True) else "")
                       + f" / 降级 {ev.get('degraded')}"
                       + f" / 超时 {ev.get('timed_out', 0)}")
        halu = gates.get("hallucination") or {}
        ground = gates.get("grounded_numbers") or {}
        lines += [
            "",
            "## 门禁（E6/02）",
            "",
            "| 门禁 | 判据 | 现值 | 结论 |",
            "|---|---|---|---|",
            f"| 幻觉 | `hallucination_rate <= 0` | {halu.get('value', '—')} | "
            f"{_verdict(halu)} |",
            f"| 正文数值溯源 | 无源大额数值 = 0 | {ground.get('violations', '—')} 条 | "
            f"{_verdict(ground)} |",
            f"| 证据完整性 | 无降级；`real` 下另须无跳过 | {ev_note} | "
            f"{_verdict(ev)} |",
            "",
            f"**总体：{'PASS' if gates.get('passed') else 'FAIL'}**"
            + ("（`--strict` 下退出码 2）" if not gates.get("passed") else ""),
            "",
            "> 幻觉率 `None` = 零数值结论（**未定义**，不是'零幻觉'），不否决；"
            "但'没有数值结论'本身由 `min_numeric_claims` 在用例级拦。",
        ]
    if m.get("degraded_excluded"):
        deg = [c["case_id"] for c in report["cases_detail"] if c["status"] == "DEGRADED"]
        stages = sorted({s for c in report["cases_detail"] for s in c.get("degraded_stages", [])})
        lines += [
            "",
            f"> ⚠️ **本轮有 {len(deg)} 条用例发生 LLM 降级，已从真实基线剔除**："
            f"{'、'.join(deg)}",
            f"> 降级阶段：{'、'.join(stages) or '未知'}。"
            "这些用例的产出其实是 **Mock 模板**，不代表真实模型能力。",
            "> 常见原因：上游 429 限流 / 余额不足 / 模型不可用。"
            "**请先解决额度问题再重跑**，否则基线不可用。",
        ]
    lines += ["", "## 用例明细", "", "| id | status | tools | llm | findings | refl | cost | assert | err |", "|---|---|---|---|---|---|---|---|---|"]
    for c in report["cases_detail"]:
        mark = {"SKIPPED": "⏭", "DEGRADED": "⚠️", "TIMEOUT": "⏱"}.get(
            c["status"], "✅" if c["assertions_ok"] else "❌")
        cost_cell = _fmt_cost(c.get("cost_usd"))
        lines.append(
            f"| {c['case_id']} | {c['status']} | {c['tool_calls']} | {c['llm_calls']} | "
            f"{c['findings']} | {c['reflect_decision']} | {cost_cell} | {mark} | "
            f"{(c.get('skipped_reason') or str(c['failed_assertions']))[:40]} |"
        )
    return "\n".join(lines)


def render_ci_markdown(report: dict[str, Any], comparison: Any,
                       baseline_path: str | None) -> str:
    """CI 摘要：结论 + 阻断理由 + WARN + 关键 delta。"""
    m = report.get("metrics") or {}
    lines = [f"## eval-gate: {comparison.verdict}", "",
             f"- baseline: `{baseline_path}`（{len(comparison.per_case_delta)} 个可比用例）",
             f"- mode: `{report.get('mode')}`",
             f"- 断言通过率: {m.get('pass_rate')}，judge 均分: {m.get('judge_avg_score')}，"
             f"数值 claim: {m.get('numeric_claims_total')}，"
             f"溯源: {m.get('traced_claims_total')}/{m.get('numeric_claims_total')}",
             f"- delta: 断言 {comparison.mean_assert_delta}，"
             f"judge {comparison.mean_score_delta}，成本 {comparison.cost_delta}"]
    if comparison.new_invariant_failures:
        lines += ["", "### 新增不变量失败（BLOCK）", ""]
        lines += [f"- {r}" for r in comparison.new_invariant_failures]
    other = [r for r in comparison.reasons
             if r not in comparison.new_invariant_failures]
    if other:
        lines += ["", "### 其他阻断理由", ""]
        lines += [f"- {r}" for r in other]
    if comparison.warnings:
        lines += ["", "### WARN（不阻断）", ""]
        lines += [f"- {w}" for w in comparison.warnings]
    return "\n".join(lines)


def main() -> None:
    # Windows 控制台默认 GBK，编不了报告里的 ✅/❌ —— 先把 stdout/stderr 切到
    # UTF-8（errors=replace 兜底），否则 `print(md)` 在写 `--out` 之前就崩，
    # 跑了十几分钟的真实 eval 结果全部丢失（本轮实测踩到）。
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    ap = argparse.ArgumentParser(description="Data Analyst Agent eval runner")
    ap.add_argument("--mode", choices=["mock", "real", "frozen"], default="mock",
                    help="mock | real | frozen（frozen 零网络零 key）")
    ap.add_argument("--out", default=None, help="写 markdown 报告到此路径")
    ap.add_argument("--only-real", action="store_true",
                    help="只跑 requires_real 用例（真实模型下省时间/成本）")
    ap.add_argument("--ids", default="", help="只跑指定用例 id（逗号分隔）")
    ap.add_argument("--badcases", default=None,
                    help="把失败用例落盘到此目录（D39；默认不落盘）")
    ap.add_argument("--strict", action="store_true",
                    help="门禁失败时以退出码 2 结束（E6/02；默认不改退出码）")
    ap.add_argument("--baseline", default=None,
                    help="与此 baseline JSON 对比（不给 = 只出报告）")
    ap.add_argument("--save-baseline", default=None,
                    help="把本次结果存为 baseline JSON")
    ap.add_argument("--gate", action="store_true",
                    help="配合 --baseline：PASS/WARN 退出 0，BLOCK 退出 2")
    ap.add_argument("--ci", action="store_true",
                    help="等价于 --gate，并额外输出 CI 友好的 markdown 摘要")
    ap.add_argument("--frozen-dir", default=None,
                    help="frozen fixture 目录（默认 tests/fixtures/eval_frozen）")
    ap.add_argument("--record-fixtures", default=None,
                    help="重新录制 frozen fixture 到此目录")
    args = ap.parse_args()

    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    report = evaluate(args.mode, only_real=args.only_real, ids=ids or None,
                      badcase_dir=args.badcases, frozen_dir=args.frozen_dir,
                      record_fixtures=args.record_fixtures)
    md = render_markdown(report)
    print(md)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md, encoding="utf-8")
        print(f"\n[report] -> {p}")
    # 简洁 JSON 行，便于脚本化读取
    print("\n[metrics-json]", report["metrics"])

    if args.save_baseline:
        blp = baseline_mod.save_baseline(report, args.save_baseline)
        print(f"\n[baseline] -> {blp}")

    # 基线对比 + 分级门禁：只有显式 --gate/--ci 才改退出码
    if args.baseline:
        comparison = baseline_mod.compare(
            report, baseline_mod.load_baseline(args.baseline))
        report["baseline_comparison"] = comparison.to_dict()
        if args.ci:
            print("\n" + render_ci_markdown(report, comparison, args.baseline))
        else:
            print(f"\n[baseline-gate] {comparison.verdict}")
            for reason in comparison.reasons:
                print(f"  BLOCK: {reason}")
            for warn in comparison.warnings:
                print(f"  WARN: {warn}")
        if (args.gate or args.ci) and comparison.verdict == "BLOCK":
            print("\n[eval-gate] BLOCK —— 退出码 2", file=sys.stderr)
            sys.exit(2)
    elif args.gate or args.ci:
        print("\n[eval-gate] 未提供 --baseline，无法判定回归；退出码 0", file=sys.stderr)

    if args.strict and not (report.get("gates") or {}).get("passed", True):
        print("\n[gates] FAIL —— `--strict` 下退出码 2", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
