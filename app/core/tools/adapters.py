"""Execution adapters for non-SQLAlchemy datasource dialects.

SQLAlchemy covers SQLite / MySQL / PostgreSQL. DuckDB, Excel workbooks and
ClickHouse use their own drivers or HTTP APIs; this module keeps the same
result shape as `sql_tool.run` so the analyst sees one contract.
"""
from __future__ import annotations

import base64
import json
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

_ADAPTER_DIALECTS = {"duckdb", "excel", "clickhouse"}


def _path_from_url(url: str) -> str:
    for prefix in ("duckdb:///", "excel:///", "sqlite:///"):
        if url.startswith(prefix):
            return urllib.parse.unquote(url[len(prefix):])
    return url


def _safe_ident(name: str, fallback: str = "col") -> str:
    clean = re.sub(r"[^A-Za-z0-9_]", "_", str(name or "").strip())
    if not clean:
        clean = fallback
    if clean[0].isdigit():
        clean = f"_{clean}"
    return clean[:64]


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, str, bytes)):
        return value
    return str(value)


def _result(columns: list[str], rows: list[list[Any]], started: float, adapter: str) -> dict[str, Any]:
    return {
        "ok": True,
        "columns": columns,
        "row_count": len(rows),
        "rows": [dict(zip(columns, row)) for row in rows],
        "execution_time_ms": int((time.time() - started) * 1000),
        "adapter": adapter,
    }


def _error(message: str, adapter: str) -> dict[str, Any]:
    return {"ok": False, "error": message, "rows": [], "adapter": adapter}


def _excel_sqlite(url: str) -> sqlite3.Connection:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(f"openpyxl 未安装: {exc}") from exc
    path = Path(_path_from_url(url))
    if not path.exists():
        raise FileNotFoundError(f"Excel 文件不存在: {path}")
    wb = load_workbook(path, read_only=True, data_only=True)
    conn = sqlite3.connect(":memory:")
    try:
        for sheet in wb.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            if not rows:
                continue
            headers = [_safe_ident(h, f"col_{i + 1}") for i, h in enumerate(rows[0])]
            table = _safe_ident(sheet.title, "sheet")
            cols_sql = ", ".join(f'"{h}"' for h in headers)
            conn.execute(f'CREATE TABLE "{table}" ({cols_sql})')
            placeholders = ", ".join("?" for _ in headers)
            for row in rows[1:]:
                vals = [_cell(v) for v in row[: len(headers)]]
                if len(vals) < len(headers):
                    vals.extend([None] * (len(headers) - len(vals)))
                conn.execute(f'INSERT INTO "{table}" VALUES ({placeholders})', vals)
        conn.commit()
    finally:
        wb.close()
    return conn


def _clickhouse_query(url: str, sql: str, timeout_s: int) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url.replace("clickhouse+http://", "http://").replace("clickhouse://", "http://"))
    base = f"{parsed.scheme}://{parsed.hostname}"
    if parsed.port:
        base += f":{parsed.port}"
    if parsed.path and parsed.path != "/":
        base += parsed.path.rstrip("/")
    params = urllib.parse.urlencode({"query": sql, "default_format": "JSON"})
    req = urllib.request.Request(f"{base}/?{params}", method="POST")
    if parsed.username:
        token = base64.b64encode(f"{parsed.username}:{parsed.password or ''}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    with urllib.request.urlopen(req, timeout=max(1, timeout_s)) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    columns = [m.get("name", "") for m in payload.get("meta") or []]
    rows = [[row.get(c) for c in columns] for row in payload.get("data") or []]
    return {"columns": columns, "rows": rows}


def execute_query(url: str, dialect: str, sql: str, *, timeout_s: int = 30, max_rows: int = 1000) -> Optional[dict[str, Any]]:
    """Execute a read-only query for a non-SQLAlchemy dialect.

    Returns `None` when the dialect should be handled by SQLAlchemy.
    """
    d = (dialect or "").strip().lower()
    if d not in _ADAPTER_DIALECTS:
        return None
    started = time.time()
    try:
        if d == "duckdb":
            try:
                import duckdb  # type: ignore
            except ImportError as exc:
                return _error(f"duckdb 未安装: {exc}", d)
            path = _path_from_url(url)
            if not Path(path).exists():
                return _error(f"DuckDB 文件不存在: {path}", d)
            con = duckdb.connect(path, read_only=True)
            try:
                cur = con.execute(sql)
                columns = [c[0] for c in (cur.description or [])]
                rows = [list(r) for r in cur.fetchmany(max_rows)]
            finally:
                con.close()
            return _result(columns, rows, started, d)
        if d == "excel":
            conn = _excel_sqlite(url)
            try:
                cur = conn.execute(sql)
                columns = [c[0] for c in (cur.description or [])]
                rows = [list(r) for r in cur.fetchmany(max_rows)]
            finally:
                conn.close()
            return _result(columns, rows, started, d)
        if d == "clickhouse":
            payload = _clickhouse_query(url, sql, timeout_s)
            rows = payload["rows"][:max_rows]
            return _result(payload["columns"], rows, started, d)
    except Exception as exc:
        return _error(f"{type(exc).__name__}: {exc}", d)
    return None


def list_tables(url: str, dialect: str) -> Optional[list[dict[str, Any]]]:
    """List tables/columns for adapter dialects. Returns None for SQLAlchemy dialects."""
    d = (dialect or "").strip().lower()
    if d not in _ADAPTER_DIALECTS:
        return None
    if d == "duckdb":
        try:
            import duckdb  # type: ignore
        except ImportError:
            return []
        path = _path_from_url(url)
        if not Path(path).exists():
            return []
        con = duckdb.connect(path, read_only=True)
        try:
            names = [r[0] for r in con.execute("SHOW TABLES").fetchall()]
            out = []
            for name in names:
                cols = con.execute(f'DESCRIBE "{name}"').fetchall()
                out.append({
                    "table": name,
                    "columns": [{"name": c[0], "type": str(c[1])} for c in cols],
                    "row_count": None,
                })
            return out
        finally:
            con.close()
    if d == "excel":
        try:
            from openpyxl import load_workbook
        except ImportError:
            return []
        path = Path(_path_from_url(url))
        if not path.exists():
            return []
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            out = []
            for sheet in wb.worksheets:
                first = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), None)
                headers = list(first or [])
                out.append({
                    "table": _safe_ident(sheet.title, "sheet"),
                    "columns": [{"name": _safe_ident(h, f"col_{i + 1}"), "type": "text"} for i, h in enumerate(headers)],
                    "row_count": max(0, (sheet.max_row or 1) - 1),
                })
            return out
        finally:
            wb.close()
    if d == "clickhouse":
        try:
            payload = _clickhouse_query(url, "SHOW TABLES", 15)
            out = []
            for row in payload["rows"]:
                name = str(row[0])
                desc = _clickhouse_query(url, f"DESCRIBE TABLE {name}", 15)
                out.append({
                    "table": name,
                    "columns": [{"name": str(r[0]), "type": str(r[1])} for r in desc["rows"]],
                    "row_count": None,
                })
            return out
        except Exception:
            return []
    return None


__all__ = ["execute_query", "list_tables"]
