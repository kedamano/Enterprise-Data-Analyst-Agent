"""Notification delivery for proactive insights.

Channels are intentionally dependency-free:
- `in_app`: persisted in SQLite and shown in the governance center;
- `webhook`: JSON POST via urllib (fail-open, errors recorded);
- `email`: optional SMTP when SMTP_HOST is configured.
"""
from __future__ import annotations

import json
import os
import smtplib
import threading
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import new_id, now
from ..alma.sqlite_store import SqliteJsonStore

_DEFAULT_PATH = Path("data") / "alma.db"


class Notification(BaseModel):
    id: str = ""
    insight_id: str = ""
    tenant: str = ""
    channel: str = "in_app"
    target: str = ""
    title: str = ""
    body: str = ""
    status: str = "sent"  # sent | failed
    error: str = ""
    read_at: float = 0.0
    created_at: float = Field(default_factory=now)


class NotificationStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()
        self._db = SqliteJsonStore(self.path, namespace="insight_notifications")

    def _load(self) -> list[Notification]:
        raw = self._db.load([])
        if not isinstance(raw, list):
            return []
        out: list[Notification] = []
        for item in raw:
            try:
                out.append(Notification.model_validate(item))
            except Exception:
                continue
        return out

    def _save(self, rows: list[Notification]) -> None:
        self._db.save([r.model_dump() for r in rows[-2000:]])

    def list(self, *, tenant: str | None = None, unread_only: bool = False, limit: int = 100) -> list[Notification]:
        with self._lock:
            rows = self._load()
        if tenant:
            rows = [r for r in rows if (r.tenant or "default") == tenant]
        if unread_only:
            rows = [r for r in rows if not r.read_at]
        rows.reverse()
        return rows[: max(1, min(500, int(limit or 100)))]

    def add(self, notification: Notification) -> Notification:
        if not notification.id:
            notification.id = new_id("ntf")
        with self._lock:
            rows = self._load()
            rows.append(notification)
            self._save(rows)
        return notification

    def mark_read(self, notification_id: str, *, tenant: str | None = None) -> Optional[Notification]:
        with self._lock:
            rows = self._load()
            for i, row in enumerate(rows):
                if row.id != notification_id:
                    continue
                if tenant and (row.tenant or "default") != tenant:
                    return None
                row.read_at = now()
                rows[i] = row
                self._save(rows)
                return row
            return None

    def dispatch(
        self,
        insight: Any,
        *,
        channels: list[str] | None = None,
        webhook_url: str = "",
        email_to: str = "",
        tenant: str = "",
    ) -> list[Notification]:
        channels = channels or ["in_app"]
        title = str(getattr(insight, "title", "") or "主动洞察")
        body = str(getattr(insight, "detail", "") or "")
        insight_id = str(getattr(insight, "id", "") or "")
        out: list[Notification] = []
        for channel in channels:
            n = Notification(
                insight_id=insight_id,
                tenant=tenant or str(getattr(insight, "tenant", "") or ""),
                channel=channel,
                target=webhook_url if channel == "webhook" else (email_to if channel == "email" else ""),
                title=title,
                body=body,
            )
            if channel == "webhook":
                if not webhook_url:
                    n.status, n.error = "failed", "webhook_url is required"
                else:
                    try:
                        req = urllib.request.Request(
                            webhook_url,
                            data=json.dumps({"title": title, "body": body, "insight_id": insight_id}, ensure_ascii=False).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            n.status = "sent" if 200 <= resp.status < 300 else "failed"
                            if n.status == "failed":
                                n.error = f"HTTP {resp.status}"
                    except Exception as exc:
                        n.status, n.error = "failed", f"{type(exc).__name__}: {exc}"
            elif channel == "email":
                if not email_to:
                    n.status, n.error = "failed", "email_to is required"
                else:
                    try:
                        host = os.environ.get("SMTP_HOST", "")
                        if not host:
                            raise RuntimeError("SMTP_HOST is not configured")
                        port = int(os.environ.get("SMTP_PORT", "25") or 25)
                        msg = EmailMessage()
                        msg["Subject"] = title
                        msg["From"] = os.environ.get("SMTP_FROM", "insights@localhost")
                        msg["To"] = email_to
                        msg.set_content(body)
                        with smtplib.SMTP(host, port, timeout=5) as smtp:
                            user = os.environ.get("SMTP_USER", "")
                            if user:
                                smtp.login(user, os.environ.get("SMTP_PASSWORD", ""))
                            smtp.send_message(msg)
                        n.status = "sent"
                    except Exception as exc:
                        n.status, n.error = "failed", f"{type(exc).__name__}: {exc}"
            self.add(n)
            out.append(n)
        return out


_service: Optional[NotificationStore] = None
_service_lock = threading.Lock()


def get_service() -> NotificationStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = NotificationStore()
    return _service


def set_service(service: Optional[NotificationStore]) -> None:
    global _service
    _service = service


__all__ = ["Notification", "NotificationStore", "get_service", "set_service"]
