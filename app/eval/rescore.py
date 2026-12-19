"""离线重放评测：从已落盘的 checkpoint + trace 重新打分，不再调用 LLM。

用途：慢模型下整跑常被中途打断；已完成的用例不必重跑真实 LLM 就能得到
**与真实运行同一口径**的判定（`_score_state` 是唯一打分入口）。

做法：临时把 `runner.evaluate_case` 换成「读 checkpoint 重打分」的版本，
再直接调用原 `evaluate()`——指标汇总、门禁、渲染、基线落盘全部复用，
避免在两处维护同一份聚合逻辑。

用法（每个 `case=session` 一对，逗号分隔；token 由 trace 读回，读不到才标未计）::

    python -m app.eval.rescore --mode real \
        --ids q_revenue_diag:q_region_top:c_identity \
        --sessions eval_q_revenue_diag_ab12cd,eval_q_region_top_cd34ef,eval_c_identity_ef56gh \
        --out docs/progress/eval-dsh-qoder-auto-analyst-all26-final.md \
        --save-baseline docs/progress/eval-dsh-qoder-auto-analyst-all26-final.json
"""
from __future__ import annotations

import argparse
import contextlib
import sys
import time
from pathlib import Path

from app.infrastructure.observability.tracing import load_run

from . import baseline as baseline_mod
from . import runner
from .golden import GOLDEN


def _case_timings(trace_dir) -> dict[str, tuple[str, float, list[dict]]]:
    """扫 trace 目录：session -> (状态, 时长秒, spans)。

    时长由相邻 span 的起止时间估算（首末 span 的耗时和），仅用于报告展示，
    不参与任何断言/门禁判定。
    """
    base = Path(trace_dir) if trace_dir else Path("data/traces")
    out: dict[str, tuple[str, float, list[dict]]] = {}
    for f in base.glob("eval_*.jsonl"):
        sid = f.stem
        spans = load_run(sid, trace_dir=base)
        if spans and "spans" in spans[-1]:
            spans = spans[:-1]
        dur_ms = 0.0
        for s in spans:
            try:
                dur_ms = max(dur_ms, float(s.get("duration_ms") or 0))
            except (TypeError, ValueError):
                pass
        out[sid] = ("", round(dur_ms / 1000.0, 3), spans)
    return out


def rescore(*, ids: list[str], sessions: list[str], mode: str,
            trace_dir=None) -> dict:
    if len(ids) != len(sessions):
        raise SystemExit(f"--ids({len(ids)}) 与 --sessions({len(sessions)}) 数量不一致")
    session_of = dict(zip(ids, sessions))
    timings = _case_timings(trace_dir)

    def _replay(case, mode_, session_id, trace_dir_=None, *_a, **_k):
        return runner.score_checkpoint(
            case, session_id, mode_,
            duration_s=timings.get(session_id, ("", 0.0, []))[1],
            spans=timings.get(session_id, ("", 0.0, None))[2],
        )

    # `evaluate()` 会生成一个随机 sid 再调用 `evaluate_case`。重放必须让替身
    # 拿到**真实 session**，否则找不到 checkpoint——替身忽略随机 sid，按
    # case.id 改查 session_of[case.id]。
    old_case = runner.evaluate_case

    def _replay_by_case(case, mode_, _sid, trace_dir_=None, *_a, **_k):
        sid = session_of[case.id]
        return _replay(case, mode_, sid, trace_dir_)

    try:
        runner.evaluate_case = _replay_by_case  # type: ignore[assignment]
        report = runner.evaluate(mode, ids=ids, response_cache=False)
    finally:
        runner.evaluate_case = old_case  # type: ignore[assignment]
    return report


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    ap = argparse.ArgumentParser(description="离线重放评测（checkpoint + trace）")
    ap.add_argument("--mode", choices=["real", "frozen", "mock"], default="real")
    ap.add_argument("--ids", required=True, help="case_id，逗号分隔")
    ap.add_argument("--sessions", required=True,
                    help="与 --ids 一一对应的真实 session_id，逗号分隔")
    ap.add_argument("--trace-dir", default=None, help="trace 目录（默认 data/traces）")
    ap.add_argument("--out", default=None, help="markdown 报告输出路径")
    ap.add_argument("--save-baseline", default=None, help="baseline JSON 输出路径")
    ap.add_argument("--baseline", default=None, help="对比基线 JSON")
    args = ap.parse_args()

    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    sessions = [x.strip() for x in args.sessions.split(",") if x.strip()]
    t0 = time.time()
    report = rescore(ids=ids, sessions=sessions, mode=args.mode,
                     trace_dir=args.trace_dir)
    md = runner.render_markdown(report)
    print(md)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md, encoding="utf-8")
        print(f"\n[report] -> {p}")
    print("\n[metrics-json]", report["metrics"])
    if args.save_baseline:
        blp = baseline_mod.save_baseline(report, args.save_baseline)
        print(f"\n[baseline] -> {blp}")
    if args.baseline:
        comparison = baseline_mod.compare(
            report, baseline_mod.load_baseline(args.baseline))
        print(f"\n[baseline-gate] {comparison.verdict}")
        for reason in comparison.reasons:
            print(f"  BLOCK: {reason}")
    print(f"\n[done] {time.time() - t0:.1f}s, {len(GOLDEN)} golden cases")


if __name__ == "__main__":
    main()
