"""Read back a compacted tool result from the context archive.

The loop compacts old/large tool outputs to keep the context bounded.  The full
payload is stored under a content-hash key; this read-only tool lets the model
retrieve it when a detail matters, without re-running the query.
"""
from __future__ import annotations

from typing import Any

from ..context_engineering import ArchiveStore

_STORE = ArchiveStore(base_dir="data/context_archive")
_MAX_CONTENT_CHARS = 20000


def run(params: dict[str, Any]) -> dict[str, Any]:
    key = str((params or {}).get("archive_key") or (params or {}).get("key") or "").strip()
    if not key:
        return {"ok": False, "error": "缺少 archive_key"}
    try:
        content = _STORE.read(key)
    except FileNotFoundError:
        return {"ok": False, "error": f"归档不存在：{key}"}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — read failure is a normal tool error
        return {"ok": False, "error": f"归档读取失败：{exc}"}
    truncated = len(content) > _MAX_CONTENT_CHARS
    return {
        "ok": True,
        "archive_key": key,
        "content": content[:_MAX_CONTENT_CHARS],
        "chars": len(content),
        "truncated": truncated,
    }
