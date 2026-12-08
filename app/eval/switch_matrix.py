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
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.infrastructure.llm.router import reset_llm

from .runner import evaluate
from .golden import GOLDEN

logger = logging.getLogger("da.eval.switch_matrix")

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

    suite=adversarial 且未显式传 ids → 返回对抗子集；其余情况原样返回。
    """
    if suite == "adversarial" and not ids:
        return adversarial_ids()
    return ids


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
    # EVAL-MATRIX/03：suite=adversarial 时按对抗 tag 选子集，让 gate/review 类
    # 安全开关的收益在"真的会触发它们的场景"上被测量，而非在普通查询上恒为 0。
    ids = resolve_ids(ids, suite)
    rows: list[dict[str, Any]] = []
    for idx, combo in enumerate(combos):
        # 防级联熔断：换掉被上一组合污染的熔断器（StageLLM/OpenAILLM 都缓存在
        # 同一个全局 _llm，一次 reset 全部重建）。
        reset_llm()
        if idx > 0 and cooldown_s > 0:
            time.sleep(cooldown_s)
        saved = _apply_flags(combo)
        t0 = time.time()
        try:
            report = evaluate(mode, ids=ids or None, badcase_dir=badcase_dir)
            metrics = report.get("metrics", {})
            acc = acceptance_false_positive(report)
            badcases = len([
                c for c in report.get("cases_detail", [])
                if c.get("status") not in ("SKIPPED", "DEGRADED", "CLARIFY_OK")
                and not c.get("assertions_ok", True)
            ])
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
        "| 组合 | 开关 | finish率 | 溯源率 | 幻觉率 | badcase | 成本USD | 平均耗时s | 误报率 | 状态 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        def _c(v):
            return "—" if v is None else v
        if not r.get("ok"):
            lines.append(
                f"| {r['combo']} | {r['flags']} | — | — | — | — | — | "
                f"{r['wall_s']} | — | ERROR: {r['error']} |")
            continue
        lines.append(
            f"| {r['combo']} | {r['flags']} | {_c(r['finish_rate'])} | "
            f"{_c(r['traceability_rate'])} | {_c(r['hallucination_rate'])} | "
            f"{r['badcases']} | {_c(r['cost_usd'])} | {r['avg_duration_s']} | "
            f"{_c(r['accept_false_positive_rate'])} | ok |")
    lines += ["", "> 比率 '—' = 未定义（分母 0），不是 0。mock 模式不证明真实收益。"]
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
    ap.add_argument("--out-dir", default=None, help="写 switch_matrix.json/.md 到此目录")
    ap.add_argument("--badcases", default=None, help="把失败用例落盘到此目录")
    ap.add_argument("--cooldown", type=float, default=0.0,
                    help="组合间冷却秒数（real 模式防触发上游限流，默认 0）")
    args = ap.parse_args()

    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    result = run_matrix(args.mode, ids=ids or None, out_dir=args.out_dir,
                        badcase_dir=args.badcases, cooldown_s=args.cooldown)
    print(render_markdown(result))
    if args.out_dir:
        print(f"\n[outputs] -> {Path(args.out_dir).resolve()}")


if __name__ == "__main__":
    main()
