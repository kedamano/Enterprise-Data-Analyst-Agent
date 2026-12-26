"""In-process spans / metrics for Alma-style features."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

_lock = threading.Lock()
_counters: dict[str, int] = {}
_latencies: dict[str, list[float]] = {}
_errors: dict[str, int] = {}


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[dict[str, Any]]:
    """Measure one operation; failures are counted but never swallowed."""
    started = time.perf_counter()
    record: dict[str, Any] = {"name": name, "attrs": attrs, "ok": True}
    try:
        yield record
    except Exception:
        record["ok"] = False
        with _lock:
            _errors[name] = _errors.get(name, 0) + 1
        raise
    finally:
        ms = (time.perf_counter() - started) * 1000.0
        with _lock:
            _counters[name] = _counters.get(name, 0) + 1
            _latencies.setdefault(name, []).append(ms)
            if len(_latencies[name]) > 500:
                _latencies[name] = _latencies[name][-500:]


def snapshot() -> dict[str, Any]:
    with _lock:
        spans = {}
        for name, count in _counters.items():
            vals = sorted(_latencies.get(name, []))
            avg = sum(vals) / len(vals) if vals else 0.0
            p95 = vals[min(len(vals) - 1, int(len(vals) * 0.95))] if vals else 0.0
            spans[name] = {
                "count": count,
                "errors": _errors.get(name, 0),
                "avg_ms": round(avg, 2),
                "p95_ms": round(p95, 2),
            }
        return {"spans": spans, "total_spans": sum(_counters.values()), "total_errors": sum(_errors.values())}


def reset() -> None:
    with _lock:
        _counters.clear()
        _latencies.clear()
        _errors.clear()


__all__ = ["reset", "snapshot", "span"]
