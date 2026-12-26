"""In-process spans / metrics for Alma-style features."""
from __future__ import annotations

import threading
import time
import uuid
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
    trace_id = uuid.uuid4().hex
    span_id = uuid.uuid4().hex[:12]
    record: dict[str, Any] = {"name": name, "attrs": attrs, "ok": True, "trace_id": trace_id, "span_id": span_id}
    error_text = ""
    try:
        yield record
    except Exception as exc:
        record["ok"] = False
        error_text = f"{type(exc).__name__}: {exc}"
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
        try:
            from ...infrastructure.observability.otel_trace import emit_span

            emit_span(
                stage=name,
                trace_id=trace_id,
                span_id=span_id,
                status="SUCCESS" if record["ok"] else "ERROR",
                duration_ms=ms,
                error=error_text or None,
                started_at=time.time() - ms / 1000.0,
            )
        except Exception:
            pass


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
        try:
            from ...infrastructure.observability.otel_trace import is_enabled as otel_enabled

            otel = bool(otel_enabled())
        except Exception:
            otel = False
        return {"spans": spans, "total_spans": sum(_counters.values()), "total_errors": sum(_errors.values()), "otel_enabled": otel}


def reset() -> None:
    with _lock:
        _counters.clear()
        _latencies.clear()
        _errors.clear()


__all__ = ["reset", "snapshot", "span"]
