"""Performance baseline — measure first, optimize later (Alma ``docs/perf``)."""
from __future__ import annotations

import platform
import statistics
import sys
import time
from typing import Any, Callable

from ..alma.observability import snapshot as observability_snapshot


def measure(name: str, fn: Callable[[], Any], *, iterations: int = 3) -> dict[str, Any]:
    times: list[float] = []
    error = ""
    for _ in range(max(1, iterations)):
        started = time.perf_counter()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 — baseline must report, not crash
            error = f"{type(exc).__name__}: {exc}"
            break
        times.append((time.perf_counter() - started) * 1000.0)
    if not times:
        return {"name": name, "iterations": 0, "avg_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0, "p95_ms": 0.0, "ok": False, "error": error}
    ordered = sorted(times)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return {
        "name": name,
        "iterations": len(times),
        "avg_ms": round(statistics.mean(times), 3),
        "min_ms": round(min(times), 3),
        "max_ms": round(max(times), 3),
        "p95_ms": round(p95, 3),
        "ok": True,
        "error": "",
    }


def run_baseline(*, iterations: int = 3) -> dict[str, Any]:
    from ..boards.analysis_board import get_service as boards
    from ..lead.lead_service import get_service as leads
    from ..plugins.plugin_system import get_service as plugins
    from ..rearview.ledger import get_service as rearview
    from ..support.support_bot import get_service as support
    from ..swarm.swarm import get_service as swarms

    results = [
        measure("boards.list", lambda: boards().list_boards(), iterations=iterations),
        measure("leads.list", lambda: leads().list_leads(), iterations=iterations),
        measure("swarms.list", lambda: swarms().list_swarms(), iterations=iterations),
        measure("plugins.list", lambda: plugins().list_plugins(), iterations=iterations),
        measure("rearview.stats", lambda: rearview().stats(), iterations=iterations),
        measure("support.start", lambda: support().start(), iterations=iterations),
    ]
    return {
        "generated_at": time.time(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "iterations": iterations,
        "results": results,
        "observability": observability_snapshot(),
    }


__all__ = ["measure", "run_baseline"]
