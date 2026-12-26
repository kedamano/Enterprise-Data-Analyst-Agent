"""Data quality profiling — freshness, nulls, duplicates and schema drift."""
from __future__ import annotations

import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _parse_ts(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp()
        except Exception:
            continue
    return None


def profile_rows(rows: list[dict[str, Any]], *, table: str = "") -> dict[str, Any]:
    if not rows:
        return {"table": table, "row_count": 0, "columns": [], "duplicate_rows": 0, "freshness_days": None}
    columns = list(rows[0].keys())
    col_stats: list[dict[str, Any]] = []
    for col in columns:
        values = [r.get(col) for r in rows]
        nulls = sum(1 for v in values if v is None or str(v).strip() == "")
        distinct = len({str(v) for v in values if v is not None})
        col_stats.append({
            "name": col,
            "null_count": nulls,
            "null_rate": round(nulls / len(rows), 4),
            "distinct": distinct,
        })
    seen: set[str] = set()
    duplicates = 0
    for r in rows:
        key = repr(sorted((str(k), str(v)) for k, v in r.items()))
        if key in seen:
            duplicates += 1
        seen.add(key)
    freshness_days = None
    for col in ("updated_at", "created_at", "date", "dt", "timestamp"):
        if col in columns:
            stamps = [_parse_ts(r.get(col)) for r in rows]
            stamps = [s for s in stamps if s is not None]
            if stamps:
                freshness_days = round((datetime.now(timezone.utc).timestamp() - max(stamps)) / 86400.0, 2)
                break
    return {
        "table": table,
        "row_count": len(rows),
        "columns": col_stats,
        "duplicate_rows": duplicates,
        "freshness_days": freshness_days,
    }


def profile_sqlite(path: str | Path, *, table: str | None = None, limit: int = 5000) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    try:
        tables = [table] if table else [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        out = []
        for name in tables:
            rows = [dict(r) for r in conn.execute(f'SELECT * FROM "{name}" LIMIT {int(limit)}').fetchall()]
            out.append(profile_rows(rows, table=name))
        return {"path": str(p), "tables": out}
    finally:
        conn.close()


def profile_csv(path: str | Path, *, limit: int = 5000) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    with p.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = []
        for i, row in enumerate(csv.DictReader(fh)):
            if i >= limit:
                break
            rows.append(dict(row))
    return profile_rows(rows, table=p.stem)


def check_schema_drift(expected: dict[str, list[str]], actual: dict[str, list[str]]) -> dict[str, Any]:
    tables: list[dict[str, Any]] = []
    for table in sorted(set(expected) | set(actual)):
        exp = set(expected.get(table) or [])
        act = set(actual.get(table) or [])
        added = sorted(act - exp)
        removed = sorted(exp - act)
        if added or removed or table not in expected or table not in actual:
            tables.append({
                "table": table,
                "added_columns": added,
                "removed_columns": removed,
                "missing_table": table not in actual,
                "new_table": table not in expected,
            })
    return {"drifted": bool(tables), "tables": tables}


__all__ = ["check_schema_drift", "profile_csv", "profile_rows", "profile_sqlite"]
