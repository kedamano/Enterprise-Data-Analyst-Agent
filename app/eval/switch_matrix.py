"""开关矩阵 runner（EVAL-MATRIX/01）：把"我写了功能"变成"功能有正收益"。

为什么需要它
------------
项目落地了一批默认关的开关（native_tool_calling / review / blind_review /
tool_drawer / handoff / pitfall / acceptance_gate_reflection_link /
vision_routing），但**从没在真实 LLM 上跑过开/关对比**。没有对比，就无法回答
"这个开关到底带来正收益还是负收益"——企业级 Agent 最容易踩的坑就是开关一开，
误报 / 成本 / 时延比收益还大。

做什么
------
1. 定义若干**开关组合**（全关基线 + 单开 + 关键组合）；
2. 逐组合在真实 golden 子集上跑 ``evaluate()``，收集同一套 ``metrics``；
3. 汇总成对比表（finish 率 / 溯源率 / 成本 / 时延 / badcase 数），落 JSON + Markdown。

开关注入方式
------------
``get_settings()`` 是 ``@lru_cache``，同一进程返回**同一个** Settings 实例。逐组合
**改实例字段 → 跑 → 恢复字段**即可，不动环境变量（避免污染 cache_clear 链路）。
每个组合跑完必须恢复，任何异常也恢复（finally），防止污染后续组合。

用法::

    python -m app.eval.switch_matrix --mode real --ids q_revenue_diag,q_region_top
    python -m app.eval.switch_matrix --mode mock          # 结构自检，不验真实收益
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.infrastructure.llm.router import reset_llm

from .runner import evaluate
from .golden import GOLDEN
from .calibration import calibrate as _calibrate_snapshot

logger = logging.getLogger("da.eval.switch_matrix")

# GATE-BLOCK/01 校准先验的 .env 字段名。ACCEPT-03 离线校准跑通后，CLI 把实测
# 误报率持久化到该字段，让重启后的新进程（pipeline 的 nodes.run_reflection）也能
# 读到校准值，而不是只存在于当前进程内 Settings（进程退出即丢）。
CALIBRATION_ENV_KEY = "ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE"

# 参与矩阵的开关字段（必须是 Settings 上真实存在的字段名）。
# 只列"行为开关"，不含 async_analysis（不进 pipeline 决策）与 cost_*/report_lint
# （只影响报告渲染，不改变 Agent 行为）。
MATRIX_FLAGS: tuple[str, ...] = (
    "native_tool_calling_enabled",
    "review_enabled",
    "blind_review_enabled",             # 仅 review_enabled=True 时生效
    "tool_drawer_enabled",
    "handoff_compression_enabled",      # 仅 context_compression_enabled=True 时生效
    "pitfall_memory_enabled",
    "acceptance_gate_enabled",
    "acceptance_gate_reflection_link",  # 仅 acceptance_gate_enabled=True 时生效
    # ACCEPT-03 两条根因修复：any-tool 修 FP、strict 修 FN。加入矩阵后
    # suite=calibration 能直接测出"组合后误报率/漏报率是否归零"。
    "acceptance_gate_strict_value_grounded",
    "acceptance_gate_any_tool_source",
    "vision_routing_enabled",
)


@dataclass(frozen=True)
class Combo:
    """一个开关组合：{flag: value}。未列出的开关保持当前（默认）值。"""

    name: str
    flags: dict[str, bool] = field(default_factory=dict)


def default_combos() -> list[Combo]:
    """默认组合：全关基线 + 每个开关单开 + 两个联动组合。

    单开判断"单个开关的边际收益"；联动组合验证"主开关 + 依赖开关"的完整链路。
    """
    combos: list[Combo] = [Combo("baseline_all_off", {})]
    for flag in MATRIX_FLAGS:
        combos.append(Combo(f"only_{flag}", {flag: True}))
    # 联动组合：acceptance_gate + reflection_link（ACCEPT/01+ 完整链路）
    combos.append(Combo("accept_full_link", {
        "acceptance_gate_enabled": True,
        "acceptance_gate_reflection_link": True,
    }))
    # 联动组合：review + blind_review（REV/01 + REV/02 完整链路）
    combos.append(Combo("review_full_blind", {
        "review_enabled": True,
        "blind_review_enabled": True,
    }))
    # ACCEPT-03 校准闭环：any_tool 修 FP + strict 修 FN 的"组合修复"。默认矩阵
    # 必须包含这一行，否则 suite=calibration 永远测不到"修复后误报率归零"，
    # 也就无法把实测值回写 GATE-BLOCK/01 先验（默认单开只修一侧，另一侧仍有残留）。
    combos.append(Combo("accept_fix_both", {
        "acceptance_gate_any_tool_source": True,
        "acceptance_gate_strict_value_grounded": True,
    }))
    return combos


def _apply_flags(combo: Combo) -> dict[str, Any]:
    """把组合的开关值写到当前 Settings 实例上，返回 {flag: 旧值} 供恢复。

    只备份**本组合实际改动的字段**，未列出的字段不动（保持默认），恢复时也只还原这些。
    """
    from app.config import get_settings

    settings = get_settings()
    saved: dict[str, Any] = {}
    for flag, value in combo.flags.items():
        if not hasattr(settings, flag):
            # 出错前先恢复本组合已写入的字段，避免泄漏污染后续组合。
            _restore_flags(saved)
            raise AttributeError(f"Settings 没有开关字段: {flag}（组合 {combo.name}）")
        saved[flag] = getattr(settings, flag)
        setattr(settings, flag, value)
    return saved


def _restore_flags(saved: dict[str, Any]) -> None:
    from app.config import get_settings

    if not saved:
        return
    settings = get_settings()
    for flag, value in saved.items():
        setattr(settings, flag, value)


def acceptance_false_positive(report: dict[str, Any]) -> dict[str, Any]:
    """从单份 eval report 统计 ACCEPT/01 误报率（ACCEPT-02）。

    误报定义：acceptance_gate 判出 failed（acceptance_failed > 0）但 Reflection
    仍判 PASS。这是决定门禁要不要从"披露"收紧到"BLOCK"的唯一依据。
    返回 {gate_triggered, false_positive, false_positive_rate}。
    比率 None = 未定义（gate 没触发过任何用例，分母为 0）——绝不印成 0。
    """
    detail = report.get("cases_detail") or []
    gate_triggered = sum(1 for c in detail if (c.get("acceptance_failed") or 0) > 0)
    false_positive = sum(
        1 for c in detail
        if (c.get("acceptance_failed") or 0) > 0 and c.get("reflect_decision") == "PASS"
    )
    return {
        "gate_triggered": gate_triggered,
        "false_positive": false_positive,
        "false_positive_rate": round(false_positive / gate_triggered, 3)
        if gate_triggered else None,
    }


# EVAL-MATRIX/03：对抗子集的 tag 选择。普通查询场景几乎不触发 gate/review，
# 这些安全类开关的收益显不出来；只在对抗子集上跑对比，才能给出正/负收益证据。
# 排除 control/negative——那是"应当不报警"的对照组，混进来会稀释对抗信号。
_ADVERSARIAL_TAGS = frozenset({
    "adversarial", "missing_data", "honesty", "caliber", "stats",
    "grounding", "join", "report_body",
})
_CONTROL_TAGS = frozenset({"control", "negative"})


def adversarial_ids() -> list[str]:
    """对抗子集用例 id（按 tag 选，排除对照组）。

    选中规则：用例带任一对抗 tag 且**不含** control/negative tag。
    """
    out: list[str] = []
    for c in GOLDEN:
        tags = set(getattr(c, "tags", ()) or ())
        if tags & _CONTROL_TAGS:
            continue
        if tags & _ADVERSARIAL_TAGS:
            out.append(c.id)
    return out


def resolve_ids(ids: list[str] | None, suite: str) -> list[str] | None:
    """按 suite 解析最终用例 id 列表（纯函数，便于测试）。

    suite=adversarial / combined 且未显式传 ids → 返回对抗子集；其余情况原样返回。
    """
    if suite in ("adversarial", "combined") and not ids:
        return adversarial_ids()
    return ids


def _calibration_row(combo: Combo, saved: dict[str, Any], t0: float) -> dict[str, Any]:
    """suite=calibration 的单组合行：纯函数四态快照重放，零 LLM key。

    ``saved`` 里记录了本组合注入的开关；从 current Settings 读回 two-tool /
    strict 修复位，模拟 gate 在该组合下的行为，再对对抗批次重放。
    """
    from app.config import get_settings

    settings = get_settings()
    any_tool = bool(getattr(settings, "acceptance_gate_any_tool_source", False))
    strict = bool(getattr(settings, "acceptance_gate_strict_value_grounded", False))
    cal = _calibrate_snapshot(any_tool=any_tool, strict=strict)
    fp_rate = cal["false_positive_rate"]
    fn_rate = cal["false_negative_rate"]
    return {
        "combo": combo.name,
        "flags": _flag_labels(combo),
        "ok": True,
        "finish_rate": 1.0,          # 纯函数重放恒"跑通"；收益看误报/漏报率
        "pass_rate": None,
        "reflect_pass_rate": None,
        "traceability_rate": 1.0,
        "hallucination_rate": 0.0,
        "badcases": 0,
        "cost_usd": None,
        "avg_duration_s": None,
        "tokens_total": 0,
        "accept_gate_triggered": cal["gate_triggered"],
        "accept_false_positive": cal["counts"]["FP"],
        "accept_false_positive_rate": fp_rate,
        "accept_false_negative": cal["counts"]["FN"],
        "accept_false_negative_rate": fn_rate,
        "four_state": cal["counts"],
        "wall_s": round(time.time() - t0, 1),
        "error": None,
    }


def _combined_row(combo: Combo, saved: dict[str, Any], t0: float,
                  golden: dict[str, Any]) -> dict[str, Any]:
    """suite=combined：四态快照（零 key）合并 golden 背景，组成单行。

    EVAL-MATRIX/03 的现状缺口：对抗 golden 用例的 Analyst 输出大多是
    metadata finding（value 为 "0"/"3120"/"100" 这类字符串），不产生"查无出处
    数值 claim"，所以单独 suite=adversarial 时 gate_triggered 恒为 0，安全开关
    收益显示不出来。combined 把 calibration 的四态快照（必触发 gate，零 key）
    与对抗 golden 的**背景指标**合并：既有 finish/溯源/成本对比，又有误报率证据。

    不参与 GATE-BLOCK/01 先验写回（那由纯 suite=calibration 负责），避免合并
    后的误报率被 golden 侧稀释而误判"校准失败"。
    """
    cal = _calibration_row(combo, saved, t0)
    metrics = golden.get("metrics", {})
    acc = golden.get("acceptance", {})
    # 合并口径：gate 触发 = 四态快照触发 + 对抗 golden 触发；FP 同理。
    gate_triggered = cal["accept_gate_triggered"] + acc.get("gate_triggered", 0)
    false_positive = cal["accept_false_positive"] + acc.get("false_positive", 0)
    fp_rate = (round(false_positive / gate_triggered, 3) if gate_triggered else None)
    return {
        "combo": combo.name,
        "flags": _flag_labels(combo),
        "ok": True,
        "finish_rate": metrics.get("finish_rate"),
        "pass_rate": metrics.get("pass_rate"),
        "reflect_pass_rate": metrics.get("reflect_pass_rate"),
        "traceability_rate": metrics.get("traceability_rate"),
        "hallucination_rate": metrics.get("hallucination_rate"),
        "badcases": golden.get("badcases", 0),
        "cost_usd": metrics.get("cost_estimate_usd"),
        "avg_duration_s": metrics.get("avg_duration_s"),
        "tokens_total": metrics.get("tokens_total"),
        "accept_gate_triggered": gate_triggered,
        "accept_false_positive": false_positive,
        "accept_false_positive_rate": fp_rate,
        "accept_false_negative": cal["accept_false_negative"],
        "accept_false_negative_rate": cal["accept_false_negative_rate"],
        "four_state": cal["four_state"],
        "wall_s": round(time.time() - t0, 1),
        "error": None,
    }


def _calibration_feedback(result: dict[str, Any]) -> dict[str, Any]:
    """ACCEPT-03 校准闭环：把"修复后组合"的实测误报率回写 Settings 先验。

    纯函数重放产出的是 gate 两条修复（any_tool / strict）组合后误报率/漏报率
    是否归零的**量化证据**。若修复后两者都归零，说明 gate 可以安全收紧到
    BLOCK——把实测误报率写进 ``acceptance_gate_block_calibrated_fp_rate``，
    让 ``nodes.run_reflection`` 的 GATE-BLOCK/01 真正吃到校准值，而不是永远
    停留在"没人测过 → 永不收紧"的保守态。

    选择"修复后组合"的依据：flags 同时含 any_tool + strict（组合修复），
    且 ``accept_false_positive_rate`` / ``accept_false_negative_rate`` 非 None。
    返回摘要（含写回的目标组合与实测比率），供运营/测试确认闭环。
    """
    from app.config import get_settings

    settings = get_settings()
    feedback = {
        "calibrated": False,
        "fp_rate": None,
        "fn_rate": None,
        "source_combo": None,
    }
    for row in result.get("rows", []):
        if not row.get("ok"):
            continue
        flags = row.get("flags") or ""
        if ("acceptance_gate_any_tool_source=on" not in flags
                or "acceptance_gate_strict_value_grounded=on" not in flags):
            continue
        fp_rate = row.get("accept_false_positive_rate")
        fn_rate = row.get("accept_false_negative_rate")
        if fp_rate is None or fn_rate is None:
            continue
        # 组合修复后两者均归零 → 校准闭环成立，写回先验误报率供 pipeline 消费。
        if fp_rate == 0.0 and fn_rate == 0.0:
            settings.acceptance_gate_block_calibrated_fp_rate = fp_rate
            feedback.update({
                "calibrated": True,
                "fp_rate": fp_rate,
                "fn_rate": fn_rate,
                "source_combo": row.get("combo"),
            })
        break
    return feedback


def persist_calibrated_fp_rate(rate: float | None, env_path: str | Path | None = None,
                               key: str = CALIBRATION_ENV_KEY) -> bool:
    """把 GATE-BLOCK/01 校准先验持久化到 ``.env``（幂等，保留其他行）。

    ACCEPT-03 闭环的关键缺口：校准矩阵把实测误报率写进进程内 Settings，进程退出
    即丢——重启后 ``nodes.run_reflection`` 永远读不到校准值，门禁只能停留在"披露"。
    本函数把该值写进 ``.env``，让新进程从 pydantic-settings 重新加载。

    写入规则（fail-open，绝不阻断矩阵）：
    - ``rate is None``：表示"未校准"，不写（保留现场，避免清掉运营者手动配置）。
    - ``.env`` 不存在：不创建文件（CI / 只读工作区自动跳过，无副作用）。
    - 已有字段：原位替换；没有：追加到文件末尾。
    - 保留其他行内容与顺序；用 no-BOM UTF-8 写回。
    - 任何 IO / 权限异常：返回 False（打 warning，矩阵结果不受影响）。

    返回 True 表示确实写入了（含写回原值），False 表示未写入（无 .env / 异常）。
    """
    if rate is None:
        return False
    if env_path is None:
        # pydantic-settings 默认读项目根的 .env；CLI 从项目根跑，直接同源。
        env_path = Path(".env")
    env_path = Path(env_path)
    if not env_path.exists():
        logger.warning("校准先验未持久化：%s 不存在（CI/只读环境自动跳过）", env_path)
        return False
    try:
        # 读原文件（保留现有行，含注释与空白），按行处理避免破坏格式。
        lines = env_path.read_text(encoding="utf-8").splitlines()
        new_line = f"{key}={rate}"
        found = False
        out: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith(f"{key}="):
                # 只替换**非注释**的目标字段；注释行（# ACCEPTANCE_...=）不碰。
                out.append(new_line)
                found = True
            else:
                out.append(line)
        if not found:
            # 追加到末尾；先补一个换行，防止"最后一行无换行 + 追加"黏连。
            if out and out[-1] != "":
                out.append("")
            out.append(new_line)
        # 显式 newline=""：让 Path.write_text 不把 \n 转成 \r\n（no-BOM 逐字符）。
        # splitlines 已去掉行尾，这里用 \n 统一，保持 Linux 习惯。
        env_path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="")
        logger.info("校准先验已持久化：%s=%s → %s", key, rate, env_path)
        return True
    except OSError as exc:
        logger.warning("校准先验持久化失败（fail-open）：%s", exc)
        return False


def _flag_labels(combo: Combo) -> str:
    if not combo.flags:
        return "(全关基线)"
    return ",".join(
        f"{k}={'on' if v else 'off'}" for k, v in sorted(combo.flags.items())
    )


def run_matrix(mode: str = "real", ids: list[str] | None = None,
               combos: list[Combo] | None = None, out_dir=None,
               badcase_dir=None, cooldown_s: float = 0.0,
               suite: str = "all") -> dict[str, Any]:
    """逐组合跑 evaluate，汇总对比表。

    mode=real 需 LLM_API_KEY（真实收益证据）；mode=mock 用于结构自检。
    每组合跑完在 finally 里恢复开关，任何单组合异常都被隔离成一行 error，
    不带走整次矩阵。

    防级联熔断（EVAL-MATRIX/02）：每个 LLM 实例自带熔断器（60s recovery 窗口，
    远大于单组合耗时）。逐组合连跑一旦触发上游限流，熔断打开后会**级联短路
    后面所有组合**（实测：基线 82s 正常，后续 11 个组合全 14s 短路 finish=0）。
    因此每个组合前 ``reset_llm()`` 换全新熔断器，让每个组合都拿到公平一次机会；
    real 模式可用 ``cooldown_s`` 在组合间退避，进一步降低触发限流的概率。
    """
    combos = combos or default_combos()
    # EVAL-MATRIX/03：suite=adversarial/combined 时按对抗 tag 选子集，让 gate/review 类
    # 安全开关的收益在"真的会触发它们的场景"上被测量，而非在普通查询上恒为 0。
    ids = resolve_ids(ids, suite)
    is_calibration = suite == "calibration"
    is_combined = suite == "combined"
    # EVAL-MATRIX/03 闭环：combined 只跑**一次**对抗 golden 背景探针（默认组合
    # 下），后续逐组合只重放零 key 四态快照并叠加这份背景。避免 14 组合 × 全量
    # golden evaluate 的重复成本（实测卡死），同时保留对抗收益对比的完整性。
    combined_golden: dict[str, Any] = {}
    if is_combined and combos:
        reset_llm()
        try:
            probe = evaluate(mode, ids=ids or None, badcase_dir=badcase_dir)
            probe_acc = acceptance_false_positive(probe)
            combined_golden = {
                "metrics": probe.get("metrics", {}),
                "acceptance": probe_acc,
                "badcases": len([
                    c for c in probe.get("cases_detail", [])
                    if c.get("status") not in ("SKIPPED", "DEGRADED", "CLARIFY_OK")
                    and not c.get("assertions_ok", True)
                ]),
            }
        except Exception as exc:  # noqa: BLE001
            # 背景探针失败不阻塞矩阵：仍逐组合重放四态快照，背景置空并标注。
            logger.warning("combined golden 背景探针失败（继续四态重放）: %s", exc)
            combined_golden = {"metrics": {}, "acceptance": {}, "badcases": 0}
    rows: list[dict[str, Any]] = []
    for idx, combo in enumerate(combos):
        # 防级联熔断：换掉被上一组合污染的熔断器（StageLLM/OpenAILLM 都缓存在
        # 同一个全局 _llm，一次 reset 全部重建）。
        reset_llm()
        if idx > 0 and cooldown_s > 0:
            time.sleep(cooldown_s)
        t0 = time.time()
        saved: dict[str, Any] = {}
        try:
            # 开关注入也在 try 内：未知字段名等注入错误被隔离成 error 行，
            # 不带走整次矩阵（与 evaluate 失败同一条隔离纪律）。
            saved = _apply_flags(combo)
            if is_calibration:
                # ACCEPT-03：零 LLM key 的对抗快照重放。四态快照必触发 gate，
                # 误报率分母不再为 0；组合开关（any_tool/strict）的收益直接可测。
                rows.append(_calibration_row(combo, saved, t0))
            elif is_combined:
                # EVAL-MATRIX/03 闭环：四态快照 + 对抗 golden 背景合并。
                rows.append(_combined_row(combo, saved, t0, combined_golden))
            else:
                report = evaluate(mode, ids=ids or None, badcase_dir=badcase_dir)
                metrics = report.get("metrics", {})
                acc = acceptance_false_positive(report)
                badcases = len([
                    c for c in report.get("cases_detail", [])
                    if c.get("status") not in ("SKIPPED", "DEGRADED", "CLARIFY_OK")
                    and not c.get("assertions_ok", True)
                ])
                # 测量诚信：real 模式下 quota/限流会让 runner 静默降级成 mock
                # （DEGRADED）。这些行**不计分**，矩阵必须把"降级剔除"带出来，
                # 否则 quota 耗尽的一批 mock 结果会被误报成真实模型的收益（违背
                # 铁律 6："无 key/限流前不得声称已达标"）。
                degraded_excluded = int(metrics.get("degraded_excluded") or 0)
                real_evidence_ok = not degraded_excluded
                rows.append({
                    "combo": combo.name,
                    "flags": _flag_labels(combo),
                    "ok": True,
                    "finish_rate": metrics.get("finish_rate"),
                    "pass_rate": metrics.get("pass_rate"),
                    "reflect_pass_rate": metrics.get("reflect_pass_rate"),
                    "traceability_rate": metrics.get("traceability_rate"),
                    "hallucination_rate": metrics.get("hallucination_rate"),
                    "badcases": badcases,
                    # 降级剔除数 > 0 → 该组合的分数含 mock 降级，**不能作为开关收益证据**
                    "degraded_excluded": degraded_excluded,
                    "real_evidence_ok": real_evidence_ok,
                    "cost_usd": metrics.get("cost_estimate_usd"),
                    "avg_duration_s": metrics.get("avg_duration_s"),
                    "tokens_total": metrics.get("tokens_total"),
                    "accept_gate_triggered": acc["gate_triggered"],
                    "accept_false_positive": acc["false_positive"],
                    "accept_false_positive_rate": acc["false_positive_rate"],
                    "wall_s": round(time.time() - t0, 1),
                    "error": None,
                })
        except Exception as exc:  # 单组合失败不带走整次矩阵
            rows.append({
                "combo": combo.name, "flags": _flag_labels(combo), "ok": False,
                "error": f"{type(exc).__name__}: {exc}", "wall_s": round(time.time() - t0, 1),
            })
        finally:
            _restore_flags(saved)

    result = {
        "mode": mode,
        "ids": ids or [],
        "suite": suite,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "rows": rows,
        "note": ("real 模式下 finish/溯源/成本/时延对比是开关收益的唯一证据；"
                 "mock 模式仅验证矩阵结构与开关注入，不证明真实收益。"),
    }
    # ACCEPT-03 校准闭环：仅 suite=calibration 时尝试把实测误报率写回 Settings
    # 先验，供 GATE-BLOCK/01 收紧决策消费。其他 suite 不污染全局配置。
    if is_calibration:
        result["calibration_feedback"] = _calibration_feedback(result)
    # 先算 feedback 再落盘：JSON/Markdown 里要包含校准闭环摘要，否则产物看不到
    # "实测误报率已写回"这一证据（顺序颠倒会导致 JSON 里 calibration_feedback=null）。
    if out_dir:
        _write_outputs(result, Path(out_dir))
    _audit_matrix_run(result)
    return result


def _audit_matrix_run(result: dict[str, Any]) -> None:
    """GOV/01: append one switch-matrix run (flags + outcomes) to the audit trail.

    The matrix is the only evidence that a given switch has positive payoff;
    recording which flags were toggled and what each combo yielded keeps that
    evidence on the same auditable chain as eval runs. Never raises.
    """
    try:
        from app.core.security import audit_store

        audit_store.record("eval", {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "event": "switch_matrix_run",
            "mode": result.get("mode"),
            "suite": result.get("suite"),
            "ids": result.get("ids"),
            "combos": [
                {"combo": r.get("combo"), "flags": r.get("flags"), "ok": r.get("ok"),
                 "finish_rate": r.get("finish_rate"),
                 "traceability_rate": r.get("traceability_rate"),
                 "accept_false_positive_rate": r.get("accept_false_positive_rate"),
                 "accept_false_negative_rate": r.get("accept_false_negative_rate"),
                 "four_state": r.get("four_state"),
                 "error": r.get("error")}
                for r in result.get("rows", [])
            ],
        })
    except Exception:  # noqa: BLE001
        logger.warning("switch-matrix audit write failed (ignored, not silent)", exc_info=True)


def render_markdown(result: dict[str, Any]) -> str:
    """把矩阵结果渲染成对比表。比率 None 渲染为 '—'（未定义 ≠ 0）。"""
    lines = [
        "# 开关矩阵对比报告",
        "",
        f"- 模式：{result['mode']}　用例：{','.join(result['ids']) or '全量'}"
        f"　套件：{result.get('suite', 'all')}"
        f"　时间：{result['generated_at']}",
        "",
        "| 组合 | 开关 | finish率 | 溯源率 | 幻觉率 | badcase | 成本USD | 平均耗时s | 误报率 | 漏报率 | 降级剔除 | 状态 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        def _c(v):
            return "—" if v is None else v
        if not r.get("ok"):
            lines.append(
                f"| {r['combo']} | {r['flags']} | — | — | — | — | — | "
                f"{r['wall_s']} | — | — | — | ERROR: {r['error']} |")
            continue
        degraded_excluded = int(r.get("degraded_excluded") or 0)
        real_ok = bool(r.get("real_evidence_ok", True))
        if degraded_excluded > 0:
            # quota/限流导致降级成 mock 的组合：分数含 mock，不能当作真实收益证据
            status = f"⚠️ DEGRADED（mock降级 {degraded_excluded} 条，非真实模型）"
        elif real_ok:
            status = "ok（真实模型）"
        else:
            status = "ok"
        lines.append(
            f"| {r['combo']} | {r['flags']} | {_c(r['finish_rate'])} | "
            f"{_c(r['traceability_rate'])} | {_c(r['hallucination_rate'])} | "
            f"{r['badcases']} | {_c(r['cost_usd'])} | {r['avg_duration_s']} | "
            f"{_c(r['accept_false_positive_rate'])} | "
            f"{_c(r.get('accept_false_negative_rate'))} | "
            f"{degraded_excluded} | {status} |")
    lines += ["", "> 比率 '—' = 未定义（分母 0），不是 0。mock 模式不证明真实收益。",
              "> **DEGRADED** 列 > 0：本组合因上游 429/限流/额度耗尽降级成 mock，"
              "其指标不能作为开关收益证据（重跑前请先恢复 API 额度）。"]
    return "\n".join(lines)


def _write_outputs(result: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "switch_matrix.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "switch_matrix.md").write_text(
        render_markdown(result), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="开关矩阵对比 runner（EVAL-MATRIX/01）")
    ap.add_argument("--mode", choices=["mock", "real", "frozen"], default="real",
                    help="real=真实收益证据（需 LLM_API_KEY）；mock=结构自检")
    ap.add_argument("--ids", default="", help="只跑指定用例 id（逗号分隔）；空=全量")
    ap.add_argument("--suite", choices=["all", "adversarial", "calibration", "combined"],
                    default="all",
                    help="all=全量；adversarial=只跑对抗/缺失/口径等安全用例子集；"
                         "calibration=零 LLM key 四态快照重放（测 gate 误报/漏报率）；"
                         "combined=四态快照+对抗 golden 合并（gate 收益可测）")
    ap.add_argument("--out-dir", default=None, help="写 switch_matrix.json/.md 到此目录")
    ap.add_argument("--badcases", default=None, help="把失败用例落盘到此目录")
    ap.add_argument("--cooldown", type=float, default=0.0,
                    help="组合间冷却秒数（real 模式防触发上游限流，默认 0）")
    args = ap.parse_args()

    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    result = run_matrix(args.mode, ids=ids or None, out_dir=args.out_dir,
                        badcase_dir=args.badcases, cooldown_s=args.cooldown,
                        suite=args.suite)
    # GATE-BLOCK/01 持久化闭环：只有 CLI（运营者显式跑校准）才把实测误报率写进
    # ``.env``。``run_matrix`` 本身保持无 .env 副作用（测试/库调用不污染真实配置）。
    # 校准成功（calibrated=True）时持久化；无 .env / 只读环境由 persist 自动跳过。
    if args.suite == "calibration":
        fb = result.get("calibration_feedback") or {}
        if fb.get("calibrated"):
            # 允许测试/CI 注入独立 .env 路径，避免 CLI 默认写到项目根污染真实配置。
            env_path = os.environ.get("DA_CALIBRATION_ENV_PATH") or None
            persist_calibrated_fp_rate(fb.get("fp_rate"), env_path=env_path)
    print(render_markdown(result))
    if args.out_dir:
        print(f"\n[outputs] -> {Path(args.out_dir).resolve()}")


if __name__ == "__main__":
    main()
