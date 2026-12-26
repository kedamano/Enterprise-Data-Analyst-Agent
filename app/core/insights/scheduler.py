"""Background scheduler for proactive insight scans.

The scheduler is deliberately small: a daemon thread wakes every
`interval_s`, reads a metric series snapshot, scans alert rules and dispatches
notifications. It is opt-in (env `INSIGHTS_SCHEDULER_ENABLED=true` or the API).
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .engine import InsightStore, get_service as get_insight_service
from .notifications import NotificationStore, get_service as get_notification_service

_DEFAULT_SERIES_PATH = Path("data") / "insights" / "series.json"


def default_series_provider() -> dict[str, list[float]]:
    path = Path(os.environ.get("INSIGHTS_SERIES_PATH", str(_DEFAULT_SERIES_PATH)))
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {str(k): [float(x) for x in (v or [])] for k, v in data.items()}
    except Exception:
        return {}


class InsightScheduler:
    def __init__(
        self,
        *,
        store: Optional[InsightStore] = None,
        notifications: Optional[NotificationStore] = None,
        provider: Optional[Callable[[], dict[str, list[float]]]] = None,
        interval_s: float = 300.0,
        channels: Optional[list[str]] = None,
        webhook_url: str = "",
        email_to: str = "",
        tenant: str = "",
    ) -> None:
        self.store = store or get_insight_service()
        self.notifications = notifications or get_notification_service()
        self.provider = provider or default_series_provider
        self.interval_s = max(1.0, float(interval_s or 300.0))
        self.channels = list(channels or ["in_app"])
        self.webhook_url = webhook_url or ""
        self.email_to = email_to or ""
        self.tenant = tenant or ""
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._last_run_at: float = 0.0
        self._last_result: dict[str, Any] = {}
        self._runs: int = 0

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def run_once(self, series: Optional[dict[str, list[float]]] = None) -> dict[str, Any]:
        data = series if series is not None else self.provider()
        insights = self.store.scan(data, tenant=self.tenant or "")
        dispatched: list[dict[str, Any]] = []
        for insight in insights:
            rows = self.notifications.dispatch(
                insight,
                channels=self.channels,
                webhook_url=self.webhook_url,
                email_to=self.email_to,
                tenant=self.tenant or getattr(insight, "tenant", "") or "",
            )
            dispatched.extend(r.model_dump() for r in rows)
        result = {
            "scanned_metrics": len(data),
            "created": len(insights),
            "insights": [i.model_dump() for i in insights],
            "notifications": dispatched,
        }
        with self._lock:
            self._last_run_at = time.time()
            self._last_result = result
            self._runs += 1
        return result

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:
                pass
            self._stop.wait(self.interval_s)

    def start(self, *, interval_s: Optional[float] = None) -> dict[str, Any]:
        if interval_s is not None:
            self.interval_s = max(1.0, float(interval_s))
        with self._lock:
            if self.running:
                return self.status()
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="da-insight-scheduler", daemon=True)
            self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=2.0)
        with self._lock:
            self._thread = None
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "interval_s": self.interval_s,
                "channels": list(self.channels),
                "tenant": self.tenant,
                "runs": self._runs,
                "last_run_at": self._last_run_at,
                "last_result": self._last_result,
            }


_scheduler: Optional[InsightScheduler] = None
_scheduler_lock = threading.Lock()


def get_scheduler() -> InsightScheduler:
    global _scheduler
    if _scheduler is None:
        with _scheduler_lock:
            if _scheduler is None:
                _scheduler = InsightScheduler()
    return _scheduler


def set_scheduler(scheduler: Optional[InsightScheduler]) -> None:
    global _scheduler
    _scheduler = scheduler


__all__ = [
    "InsightScheduler",
    "default_series_provider",
    "get_scheduler",
    "set_scheduler",
]
