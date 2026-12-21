"""Switch-matrix real-LLM smoke probe + full-sweep orchestration.

用法（先 smoke，确认端点可达；再 full，逐组合跑真实 LLM）：

    # 1) smoke：单用例 q_revenue_diag，验证真实 LLM 端点可达且产出结构
    python scripts/real_llm_eval.py --phase smoke --ids q_revenue_diag

    # 2) full matrix：全部默认组合 × 指定用例，落 JSON+Markdown
    python scripts/real_llm_eval.py --phase matrix --ids q_revenue_diag,q_region_top,q_category_orders

    # 3) full scenario convergence：全 golden 用例 × 全默认组合（慢，需充足额度）
    python scripts/real_llm_eval.py --phase full

环境要求：
  - .env 里 LLM_API_KEY / LLM_BASE_URL 已填（本项目已配）
  - MOCK_LLM=false（.env 已配，本脚本会覆盖为 false）

安全：单组合失败只隔离成一行 error，不带走整次矩阵；real 模式下会
在组合间按 cooldown 退避，降低上游限流概率。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")

from app.eval.switch_matrix import run_matrix, default_combos, Combo
from app.eval.golden import GOLDEN

logger = logging.getLogger("da.real_llm_eval")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _set_real_mode() -> None:
    """强制 real 模式：MOCK_LLM=false，清缓存以拾取 .env 的 LLM_API_KEY。"""
    os.environ["MOCK_LLM"] = "false"
    try:
        from app.config import get_settings
        get_settings.cache_clear()
    except Exception as exc:  # noqa: BLE001
        logger.warning("get_settings.cache_clear 失败: %s", exc)
    from app.infrastructure.llm.router import reset_llm
    reset_llm()


def phase_smoke(ids: list[str]) -> None:
    """单用例 real-LLM smoke：验证端点可达、产出结构正确。"""
    _set_real_mode()
    from app.eval.runner import evaluate
    ids = ids or ["q_revenue_diag"]
    print(f"[smoke] real-LLM evaluate on ids={ids}")
    report = evaluate("real", ids=ids)
    metrics = report.get("metrics", {})
    cases = report.get("cases_detail", [])
    print(json.dumps({
        "mode": report.get("mode"),
        "cases_run": len(cases),
        "finish_rate": metrics.get("finish_rate"),
        "cost_estimate_usd": metrics.get("cost_estimate_usd"),
        "tokens_total": metrics.get("tokens_total"),
    }, ensure_ascii=False, indent=2))
    for c in cases:
        print(f"  - {c.get('case_id')}: status={c.get('status')} "
              f"assertions_ok={c.get('assertions_ok')} "
              f"error={c.get('error')}")


def phase_matrix(ids: list[str], out_dir: str | None = None, cooldown_s: float = 15.0) -> dict:
    """switch-matrix real-LLM：全部默认组合 × 用例，落盘 JSON+Markdown。"""
    _set_real_mode()
    combos = default_combos()
    print(f"[matrix] real-LLM switch matrix: {len(combos)} combos × ids={ids}")
    result = run_matrix(
        mode="real", ids=ids, combos=combos,
        out_dir=out_dir, cooldown_s=cooldown_s, suite="all",
    )
    # 打印对比表
    try:
        from app.eval.switch_matrix import render_markdown
        print(render_markdown(result))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps(result, ensure_ascii=False, indent=2)[:4000])
    return result


def phase_full(out_dir: str | None = None, cooldown_s: float = 20.0) -> dict:
    """Full real-LLM scenario convergence：全 golden × 全默认组合（慢，需额度）。"""
    _set_real_mode()
    ids = [c.id for c in GOLDEN if not c.requires_real]
    combos = default_combos()
    print(f"[full] real-LLM full sweep: {len(combos)} combos × {len(ids)} cases = "
          f"{len(combos) * len(ids)} evaluations")
    result = run_matrix(
        mode="real", ids=ids, combos=combos,
        out_dir=out_dir, cooldown_s=cooldown_s, suite="all",
    )
    ok = sum(1 for r in result["rows"] if r.get("ok"))
    err = sum(1 for r in result["rows"] if not r.get("ok"))
    print(f"[full] done: ok={ok} error={err} total={len(result['rows'])}")
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description="Real-LLM eval: smoke / matrix / full")
    ap.add_argument("--phase", required=True, choices=["smoke", "matrix", "full"],
                    help="smoke=单用例连通性；matrix=开关矩阵；full=全量 sweep")
    ap.add_argument("--ids", default=None, help="逗号分隔用例 id（matrix/full 可选）")
    ap.add_argument("--out-dir", default=None, help="产出目录（JSON+Markdown）")
    ap.add_argument("--cooldown", type=float, default=15.0, help="组合间退避秒")
    args = ap.parse_args()

    ids = [x.strip() for x in (args.ids or "").split(",") if x.strip()] or None

    if args.phase == "smoke":
        phase_smoke(ids or ["q_revenue_diag"])
    elif args.phase == "matrix":
        phase_matrix(ids, out_dir=args.out_dir, cooldown_s=args.cooldown)
    elif args.phase == "full":
        phase_full(out_dir=args.out_dir, cooldown_s=args.cooldown)


if __name__ == "__main__":
    main()
