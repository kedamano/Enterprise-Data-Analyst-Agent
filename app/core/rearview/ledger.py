"""Rearview — a local, privacy-preserving footprint ledger.

Inspired by Alma's ``docs/rearview-design.md``. The ledger records *where an
execution actually went* using a closed vocabulary of waypoints and an honest
receipt mark:

- ``✓`` observed a real completion receipt;
- ``!`` observed an explicit failure;
- ``?`` no reliable receipt (the default; never infer success).

It never stores prompts, answers, SQL text, file names, tool arguments or user
identity. Public exports contain only ``id / at / chain / mark``; local columns
(``thread_id`` / ``session_id`` / ``kind``) stay on this machine. There is no
upload path.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import append_jsonl, atomic_write_json, new_id, now

_DEFAULT_PATH = Path("data") / "rearview" / "footprints.jsonl"
_FREEZE_DIR = Path("data") / "rearview" / "freezes"

# Closed vocabulary. Anything outside this set is dropped (fail-closed).
WAYPOINTS = frozenset(
    {
        "turn",
        "reference",
        "task",
        "provider",
        "tool",
        "sql",
        "python",
        "knowledge",
        "model",
        "artifact",
        "board",
        "review",
        "lead",
        "swarm",
        "plugin",
        "team",
        "support",
        "channel",
        "member",
        "post",
        "stall",
    }
)
MARKS = frozenset({"✓", "!", "?"})


class Footprint(BaseModel):
    id: str
    at: str
    chain: list[str]
    mark: str = "?"
    kind: str = "turn"
    thread_id: str = ""
    session_id: str = ""
    created_at: float = Field(default_factory=now)


def _minute_utc(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(ts if ts is not None else time.time()))


def public_row(fp: Footprint | dict[str, Any]) -> dict[str, Any]:
    data = fp.model_dump() if isinstance(fp, Footprint) else fp
    return {
        "id": data.get("id", ""),
        "at": data.get("at", ""),
        "chain": list(data.get("chain") or []),
        "mark": data.get("mark", "?"),
    }


class RearviewStore:
    def __init__(self, path: str | Path | None = None, freeze_dir: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self.freeze_dir = Path(freeze_dir) if freeze_dir else _FREEZE_DIR
        self._lock = threading.RLock()

    def record(
        self,
        *,
        chain: list[str],
        mark: str = "?",
        kind: str = "turn",
        thread_id: str = "",
        session_id: str = "",
        at: float | None = None,
    ) -> Optional[Footprint]:
        clean_chain = [str(w) for w in (chain or []) if str(w) in WAYPOINTS]
        if not clean_chain or len(clean_chain) != len(chain or []):
            return None
        if mark not in MARKS:
            return None
        fp = Footprint(
            id=new_id("rv"),
            at=_minute_utc(at),
            chain=clean_chain,
            mark=mark,
            kind=str(kind or "turn")[:40],
            thread_id=str(thread_id or "")[:120],
            session_id=str(session_id or "")[:120],
        )
        with self._lock:
            append_jsonl(self.path, fp.model_dump())
        return fp

    def list(
        self,
        *,
        limit: int = 100,
        mark: str | None = None,
        kind: str | None = None,
        waypoint: str | None = None,
    ) -> list[Footprint]:
        with self._lock:
            if not self.path.exists():
                return []
            rows: list[Footprint] = []
            try:
                for line in self.path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        fp = Footprint.model_validate(json.loads(line))
                    except Exception:
                        continue
                    if mark and fp.mark != mark:
                        continue
                    if kind and fp.kind != kind:
                        continue
                    if waypoint and waypoint not in fp.chain:
                        continue
                    rows.append(fp)
            except Exception:
                return []
        rows.reverse()
        return rows[: max(1, min(1000, int(limit or 100)))]

    def stats(self) -> dict[str, Any]:
        rows = self.list(limit=1000)
        by_mark = {"✓": 0, "!": 0, "?": 0}
        by_kind: dict[str, int] = {}
        by_waypoint: dict[str, int] = {}
        for fp in rows:
            by_mark[fp.mark] = by_mark.get(fp.mark, 0) + 1
            by_kind[fp.kind] = by_kind.get(fp.kind, 0) + 1
            for w in fp.chain:
                by_waypoint[w] = by_waypoint.get(w, 0) + 1
        return {
            "total": len(rows),
            "by_mark": by_mark,
            "by_kind": by_kind,
            "by_waypoint": by_waypoint,
            "recent": [public_row(fp) for fp in rows[:5]],
        }

    def export_public(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        return [public_row(fp) for fp in self.list(limit=limit)]

    def export_text(self, *, limit: int = 100000) -> str:
        rows = self.export_public(limit=limit)
        return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else "")

    def prune(self, *, keep_days: int | None = None, max_rows: int | None = None) -> dict[str, Any]:
        """Retention policy: keep the newest rows within limits."""
        with self._lock:
            rows = self.list(limit=1000000)
            original = len(rows)
            kept = rows
            if keep_days is not None and keep_days >= 0:
                cutoff = time.time() - keep_days * 86400
                kept = [r for r in kept if r.created_at >= cutoff]
            if max_rows is not None and max_rows >= 0:
                kept = kept[:max_rows]
            kept = list(reversed(kept))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            content = "\n".join(json.dumps(r.model_dump(), ensure_ascii=False) for r in kept)
            if content:
                content += "\n"
            self.path.write_text(content, encoding="utf-8")
            return {"before": original, "after": len(kept), "removed": original - len(kept)}

    def freeze(self) -> dict[str, Any]:
        rows = self.export_public(limit=100000)
        content = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
        if content:
            content += "\n"
        stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        path = self.freeze_dir / f"freeze_{stamp}.jsonl"
        with self._lock:
            self.freeze_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return {"path": str(path), "count": len(rows), "content": content}


_service: Optional[RearviewStore] = None
_service_lock = threading.Lock()


def get_service() -> RearviewStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = RearviewStore()
    return _service


def set_service(service: Optional[RearviewStore]) -> None:
    global _service
    _service = service


__all__ = [
    "Footprint",
    "MARKS",
    "RearviewStore",
    "WAYPOINTS",
    "get_service",
    "public_row",
    "set_service",
]
