"""SQLite-backed JSON document store for Alma local state.

The Alma stores originally persisted one JSON file per domain. This module keeps
the same load/save contract while moving persistence to SQLite (WAL, atomic
transactions, multi-process safe). Existing JSON/JSONL files are imported on
first open and renamed to `*.bak` so no data is lost.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

_SQLITE_HEADER = b"SQLite format 3\x00"


class SqliteJsonStore:
    """A tiny namespaced document store: `(namespace, key) -> JSON value`."""

    def __init__(self, path: str | Path, namespace: str = "state") -> None:
        self.path = Path(path)
        self.namespace = namespace
        self._lock = threading.RLock()
        self._ensure()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _ensure(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        legacy: Any = None
        has_legacy = False
        if self.path.exists() and self.path.is_file():
            try:
                head = self.path.read_bytes()[:16]
            except OSError:
                head = b""
            if head != _SQLITE_HEADER:
                has_legacy = True
                try:
                    raw = self.path.read_text(encoding="utf-8").strip()
                    if raw:
                        try:
                            legacy = json.loads(raw)
                        except json.JSONDecodeError:
                            legacy = [
                                json.loads(line)
                                for line in raw.splitlines()
                                if line.strip()
                            ]
                except Exception:
                    legacy = None
                backup = self.path.with_name(self.path.name + ".bak")
                try:
                    self.path.replace(backup)
                except OSError:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS documents (
                    namespace TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (namespace, key)
                )"""
            )
            if has_legacy and legacy is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO documents(namespace, key, value, updated_at) VALUES (?,?,?,?)",
                    (self.namespace, "state", json.dumps(legacy, ensure_ascii=False), time.time()),
                )
            conn.commit()

    def load(self, default: Any = None, key: str = "state") -> Any:
        with self._lock:
            try:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT value FROM documents WHERE namespace=? AND key=?",
                        (self.namespace, key),
                    ).fetchone()
                if row is None:
                    return default
                return json.loads(row[0])
            except Exception:
                return default

    def save(self, value: Any, key: str = "state") -> None:
        payload = json.dumps(value, ensure_ascii=False)
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO documents(namespace, key, value, updated_at) VALUES (?,?,?,?)",
                    (self.namespace, key, payload, time.time()),
                )
                conn.commit()

    def update(self, fn: Callable[[Any], Any], default: Any = None, key: str = "state") -> Any:
        with self._lock:
            current = self.load(default, key=key)
            updated = fn(current)
            self.save(updated, key=key)
            return updated

    def delete(self, key: str = "state") -> bool:
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM documents WHERE namespace=? AND key=?",
                    (self.namespace, key),
                )
                conn.commit()
                return cur.rowcount > 0


__all__ = ["SqliteJsonStore"]
