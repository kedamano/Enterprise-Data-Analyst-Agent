#!/usr/bin/env python
"""容量与稳定性实测 —— 回答「敢不敢多开副本」。

与 `bench_concurrency.py` 的区别：那个只跑一组、且缓存状态不可控（实测被
冷启动污染，P95 从 109ms 飙到 22.6s）。本脚本把变量控住：

1. **固定缓存状态**：分别测「全命中」与「全未命中」两种极端 ——
   混在一起测的数字没有解读价值。
2. **多档并发**：1 / 4 / 8 / 16，看吞吐是否随并发线性、P95 在哪一档崩。
3. **长时稳定性**：固定并发连续跑 N 轮，观察
   - 内存是否持续增长（RSS 单调上升 = 疑似泄漏）
   - 连接池是否耗尽（checkedout 是否逼近 pool.size + max_overflow）
   - 吞吐/成功率是否衰减

输出：每档一行 + 稳定性判定。**结论只认实测数字。**

```bash
MOCK_LLM=true REDIS_URL="" POSTGRES_DSN="" MILVUS_HOST="" \
  venv/Scripts/python.exe scripts/bench_capacity.py --levels 1,4,8,16
```
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WARMUP_Q = "分析各区域营收"
COLD_Q = "分析各渠道订单量"


def _warm_sid(concurrency: int, idx: int) -> str:
    """worker 实际使用的 session_id（必须与 _run_level 的默认命名一致）。"""
    return f"cap_c{concurrency}_{idx}"


def _rss_mb() -> float:
    """当前进程 RSS（MB）。"""
    try:
        if sys.platform == "win32":
            import ctypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", ctypes.c_uint), ("PageFaultCount", ctypes.c_uint),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]

            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
            return pmc.WorkingSetSize / 1024 / 1024
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:
        return -1.0


def _pool_stats() -> dict:
    """SQLAlchemy 连接池状态（取不到就如实说）。"""
    try:
        from app.core.tools import sql_tool
        eng = sql_tool._get_engine("sqlite:///./data/sample_enterprise.db", 30)
        p = eng.pool
        return {"size": p.size(), "checkedout": p.checkedout(),
                "overflow": p.overflow(), "checkedin": p.checkedin()}
    except Exception as exc:
        return {"error": str(exc)[:80]}


def _one(client, sid: str, query: str) -> dict:
    t0 = time.perf_counter()
    try:
        r = client.post("/api/v1/chat/analyze",
                        json={"query": query, "session_id": sid})
        ms = (time.perf_counter() - t0) * 1000
        body = r.json() if r.status_code == 200 else {}
        return {"ms": ms, "code": r.status_code, "status": body.get("status"),
                "cache_hit": bool(body.get("cache_hit"))}
    except Exception as exc:
        return {"ms": (time.perf_counter() - t0) * 1000, "code": 0,
                "error": str(exc)[:120]}


def _run_level(app, concurrency: int, per_thread: int, query: str,
               *, sid: str | None = None) -> dict:
    from fastapi.testclient import TestClient

    results: list[dict] = []
    lock = threading.Lock()

    def worker(idx: int):
        client = TestClient(app)
        session = sid if sid else f"cap_c{concurrency}_{idx}"
        for _ in range(per_thread):
            out = _one(client, session, query)
            with lock:
                results.append(out)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(concurrency)]
    t0 = time.perf_counter()
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    wall = time.perf_counter() - t0

    lat = sorted(r["ms"] for r in results)
    n = len(lat)

    def pct(p):
        return lat[min(n - 1, max(0, int(round(p * (n - 1)))))]

    ok = [r for r in results if r["code"] == 200 and r.get("status") in ("FINISH", "CLARIFY")]
    return {
        "concurrency": concurrency, "requests": n, "wall_s": round(wall, 3),
        "throughput_rps": round(n / wall, 2) if wall else None,
        "success_rate": round(len(ok) / n, 4) if n else None,
        "cache_hit_rate": round(sum(1 for r in results if r.get("cache_hit")) / n, 4) if n else None,
        "p50_ms": round(pct(.5), 1), "p95_ms": round(pct(.95), 1),
        "p99_ms": round(pct(.99), 1), "max_ms": round(lat[-1], 1) if lat else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="容量与稳定性实测")
    ap.add_argument("--levels", default="1,4,8,16")
    ap.add_argument("--per-thread", type=int, default=5)
    ap.add_argument("--stability-rounds", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    os.environ["MOCK_LLM"] = "true"
    os.environ.setdefault("REDIS_URL", "")
    os.environ.setdefault("POSTGRES_DSN", "")
    os.environ.setdefault("MILVUS_HOST", "")
    os.environ.setdefault("AUTH_ENABLED", "false")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import app

    levels = [int(x) for x in args.levels.split(",") if x.strip()]
    out = {"levels": [], "stability": {},
           "note": "本机单进程 TestClient；生产容量需在目标部署形态下复测"}

    print("=== 冷启动（全未命中，最坏情况）===")
    for c in levels:
        r = _run_level(app, c, args.per_thread, COLD_Q)
        r["cache"] = "cold"
        out["levels"].append(r)
        print(f"  并发{c:>3}  {r['requests']:>3}请求 {r['wall_s']:>7}s "
              f"{r['throughput_rps']:>7} req/s  成功率{r['success_rate']:<6} "
              f"P50 {r['p50_ms']:>8}ms  P95 {r['p95_ms']:>9}ms  命中{r['cache_hit_rate']}")

    print("\n=== 热态（全命中）===")
    # ⚠️ 必须预热**所有并发槽**的 session：worker 用 `cap_c{concurrency}_{idx}`
    # 作 session_id，只预热一个的话其余槽首请求仍是冷的（实测：并发 4 时
    # 吞吐从 71 req/s 掉回 1.9 req/s、命中率 0.8 —— 「热态」根本没成立）。
    for c in levels:
        for idx in range(c):
            _run_level(app, 1, 1, WARMUP_Q, sid=_warm_sid(c, idx))
    for c in levels:
        r = _run_level(app, c, args.per_thread, WARMUP_Q)
        r["cache"] = "warm"
        out["levels"].append(r)
        print(f"  并发{c:>3}  {r['requests']:>3}请求 {r['wall_s']:>7}s "
              f"{r['throughput_rps']:>7} req/s  成功率{r['success_rate']:<6} "
              f"P50 {r['p50_ms']:>8}ms  P95 {r['p95_ms']:>9}ms  命中{r['cache_hit_rate']}")

    print(f"\n=== 长时稳定性（并发 4 连续 {args.stability_rounds} 轮）===")
    rss0 = _rss_mb()
    rounds = []
    for i in range(args.stability_rounds):
        r = _run_level(app, 4, args.per_thread, COLD_Q)
        rounds.append(r)
        print(f"  轮{i+1}  吞吐{r['throughput_rps']:>7} req/s  P95 {r['p95_ms']:>9}ms  "
              f"成功率{r['success_rate']:<6}")
    rss1 = _rss_mb()
    pool = _pool_stats()

    growth = (rss1 - rss0) if (rss0 > 0 and rss1 > 0) else None
    rates = [r["throughput_rps"] for r in rounds if r["throughput_rps"]]
    leak = bool(growth is not None and rss0 > 0 and growth / rss0 > 0.2)
    degrade = bool(rates and min(rates) < 0.7 * max(rates))
    out["stability"] = {
        "rounds": rounds, "rss_start_mb": round(rss0, 1), "rss_end_mb": round(rss1, 1),
        "rss_growth_mb": round(growth, 1) if growth is not None else None,
        "pool": pool, "suspected_leak": leak, "throughput_degraded": degrade,
    }
    print(f"\n  RSS {rss0:.1f}MB -> {rss1:.1f}MB（{growth:+.1f}MB）"
          if growth is not None else "\n  RSS 不可用")
    print(f"  连接池: {pool}")
    print(f"  判定: 疑似内存泄漏={leak}  吞吐衰减={degrade}")

    p = Path(__file__).resolve().parent / "capacity-report.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告写入 {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
