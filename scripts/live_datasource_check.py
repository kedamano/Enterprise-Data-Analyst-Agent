"""Probe configured live data sources and middleware without mutating them.

Reads ``DATA_DB_URL`` / ``DATA_SOURCES`` plus the standard live-test env vars
(``MYSQL_DSN``, ``POSTGRES_DSN``, ``REDIS_URL``, ``MILVUS_URI`` /
``MILVUS_LITE_PATH``, ``CLICKHOUSE_URL``, ``DUCKDB_PATH``, ``EXCEL_PATH``).
Each source is probed with a read-only ``SELECT 1`` / ``PING`` / connect call.

Usage::

    python scripts/live_datasource_check.py --env-file .env \
        --out docs/progress/live-datasources.md

Exit codes: 0 = no FAIL, 1 = at least one configured source failed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

PASS, SKIP, FAIL = "PASS", "SKIP", "FAIL"


@dataclass
class Probe:
    name: str
    dialect: str
    target: str
    status: str
    detail: str


def _load_env_file(path: str | None) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path:
        return env
    p = Path(path)
    if not p.exists():
        return env
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            env[key] = val
    return env


def _env(env_file: dict[str, str], key: str, default: str = "") -> str:
    return os.environ.get(key, env_file.get(key, default))


def _mask(url: str) -> str:
    if url.startswith("sqlite") or url.startswith("duckdb") or url.startswith("excel"):
        return url
    return re.sub(r"(://[^:/?#]+:)[^@]+(@)", r"\1***\2", url)


def _infer_dialect(url: str) -> str:
    low = url.lower()
    if low.startswith("mysql") or low.startswith("mariadb"):
        return "mysql"
    if low.startswith("postgres"):
        return "postgresql"
    if low.startswith("redis"):
        return "redis"
    if low.startswith("clickhouse"):
        return "clickhouse"
    if low.startswith("duckdb"):
        return "duckdb"
    if low.startswith("excel"):
        return "excel"
    if low.startswith("sqlite"):
        return "sqlite"
    if low.startswith("http") and "milvus" in low:
        return "milvus"
    return "unknown"


def _probe_sqlalchemy(name: str, url: str, dialect: str) -> Probe:
    try:
        from sqlalchemy import create_engine, text
    except ImportError as exc:
        return Probe(name, dialect, _mask(url), SKIP, f"sqlalchemy 未安装: {exc}")
    try:
        eng = create_engine(url, pool_pre_ping=True)
        with eng.connect() as conn:
            if dialect == "mysql":
                row = conn.execute(text("SELECT VERSION()")).scalar()
            elif dialect == "postgresql":
                row = conn.execute(text("SELECT version()")).scalar()
            else:
                row = conn.execute(text("SELECT 1")).scalar()
        eng.dispose()
        return Probe(name, dialect, _mask(url), PASS, f"SELECT 1 成功: {str(row)[:120]}")
    except Exception as exc:
        return Probe(name, dialect, _mask(url), FAIL, f"{type(exc).__name__}: {str(exc)[:200]}")


def _probe_redis(name: str, url: str) -> Probe:
    try:
        import redis
    except ImportError as exc:
        return Probe(name, "redis", _mask(url), SKIP, f"redis 未安装: {exc}")
    try:
        client = redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3)
        pong = client.ping()
        return Probe(name, "redis", _mask(url), PASS if pong else FAIL,
                     f"PING -> {pong}")
    except Exception as exc:
        return Probe(name, "redis", _mask(url), FAIL, f"{type(exc).__name__}: {str(exc)[:200]}")


def _probe_milvus(name: str, uri: str) -> Probe:
    try:
        from pymilvus import MilvusClient
    except ImportError as exc:
        return Probe(name, "milvus", _mask(uri), SKIP, f"pymilvus 未安装: {exc}")
    try:
        client = MilvusClient(uri=uri)
        cols = client.list_collections()
        return Probe(name, "milvus", _mask(uri), PASS, f"list_collections={len(cols)}")
    except Exception as exc:
        return Probe(name, "milvus", _mask(uri), FAIL, f"{type(exc).__name__}: {str(exc)[:200]}")


def _probe_clickhouse(name: str, url: str) -> Probe:
    try:
        base = url.replace("clickhouse+http://", "http://").replace("clickhouse://", "http://")
        parsed = urllib.parse.urlparse(base)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 8123
        query = urllib.parse.urlencode({"query": "SELECT 1"})
        req = urllib.request.Request(f"http://{host}:{port}/?{query}", method="POST")
        if parsed.username:
            import base64
            token = base64.b64encode(f"{parsed.username}:{parsed.password or ''}".encode()).decode()
            req.add_header("Authorization", f"Basic {token}")
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = resp.read().decode("utf-8", "replace").strip()
        return Probe(name, "clickhouse", _mask(url), PASS, f"SELECT 1 -> {body[:80]}")
    except Exception as exc:
        return Probe(name, "clickhouse", _mask(url), FAIL, f"{type(exc).__name__}: {str(exc)[:200]}")


def _probe_duckdb(name: str, url: str) -> Probe:
    try:
        import duckdb
    except ImportError as exc:
        return Probe(name, "duckdb", _mask(url), SKIP, f"duckdb 未安装: {exc}")
    try:
        path = url[len("duckdb:///"):] if url.startswith("duckdb:///") else url
        con = duckdb.connect(path, read_only=True)
        row = con.execute("SELECT 1").fetchone()
        con.close()
        return Probe(name, "duckdb", _mask(url), PASS, f"SELECT 1 -> {row}")
    except Exception as exc:
        return Probe(name, "duckdb", _mask(url), FAIL, f"{type(exc).__name__}: {str(exc)[:200]}")


def _probe_excel(name: str, url: str) -> Probe:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        return Probe(name, "excel", _mask(url), SKIP, f"openpyxl 未安装: {exc}")
    try:
        path = url[len("excel:///"):] if url.startswith("excel:///") else url
        wb = load_workbook(path, read_only=True, data_only=True)
        sheets = list(wb.sheetnames)
        wb.close()
        return Probe(name, "excel", _mask(url), PASS, f"sheets={sheets}")
    except Exception as exc:
        return Probe(name, "excel", _mask(url), FAIL, f"{type(exc).__name__}: {str(exc)[:200]}")


def _probe_sqlite(name: str, url: str) -> Probe:
    try:
        from sqlalchemy import create_engine, text
    except ImportError as exc:
        return Probe(name, "sqlite", _mask(url), SKIP, f"sqlalchemy 未安装: {exc}")
    try:
        eng = create_engine(url, pool_pre_ping=True)
        with eng.connect() as conn:
            row = conn.execute(text("SELECT 1")).scalar()
        eng.dispose()
        return Probe(name, "sqlite", _mask(url), PASS, f"SELECT 1 -> {row}")
    except Exception as exc:
        return Probe(name, "sqlite", _mask(url), FAIL, f"{type(exc).__name__}: {str(exc)[:200]}")


def _probe_one(name: str, url: str, dialect: str | None = None) -> Probe:
    d = (dialect or _infer_dialect(url)).lower()
    if d in ("mysql", "mariadb"):
        return _probe_sqlalchemy(name, url, "mysql")
    if d in ("postgres", "postgresql", "pg"):
        return _probe_sqlalchemy(name, url, "postgresql")
    if d == "redis":
        return _probe_redis(name, url)
    if d == "milvus":
        return _probe_milvus(name, url)
    if d == "clickhouse":
        return _probe_clickhouse(name, url)
    if d == "duckdb":
        return _probe_duckdb(name, url)
    if d == "excel":
        return _probe_excel(name, url)
    if d == "sqlite":
        return _probe_sqlite(name, url)
    return Probe(name, d, _mask(url), SKIP, f"未知方言: {d}")


def _configured_sources(env_file: dict[str, str]) -> list[tuple[str, str, str | None]]:
    out: list[tuple[str, str, str | None]] = []
    main = _env(env_file, "DATA_DB_URL", "").strip()
    if main:
        out.append(("main", main, _env(env_file, "DATA_DB_DIALECT", "") or None))
    raw = _env(env_file, "DATA_SOURCES", "").strip()
    if raw:
        try:
            items = json.loads(raw)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("url"):
                        out.append((str(item.get("name") or "source"),
                                    str(item["url"]), item.get("dialect")))
        except Exception:
            for part in raw.split(","):
                if "=" in part:
                    name, url = part.split("=", 1)
                    out.append((name.strip(), url.strip(), None))
    for env_name, label, dialect in (
        ("MYSQL_DSN", "mysql_live", "mysql"),
        ("POSTGRES_DSN", "postgres_live", "postgresql"),
        ("REDIS_URL", "redis_live", "redis"),
        ("MILVUS_URI", "milvus_live", "milvus"),
        ("MILVUS_LITE_PATH", "milvus_lite", "milvus"),
        ("CLICKHOUSE_URL", "clickhouse_live", "clickhouse"),
        ("DUCKDB_PATH", "duckdb_live", "duckdb"),
        ("EXCEL_PATH", "excel_live", "excel"),
    ):
        val = _env(env_file, env_name, "").strip()
        if val:
            if env_name == "MILVUS_LITE_PATH" and not val.startswith("http"):
                val = val if val.endswith(".db") else val + ".db"
            out.append((label, val, dialect))
    # de-duplicate by (name, url)
    seen: set[tuple[str, str]] = set()
    unique: list[tuple[str, str, str | None]] = []
    for item in out:
        key = (item[0], item[1])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def render_markdown(probes: list[Probe]) -> str:
    counts = {PASS: 0, SKIP: 0, FAIL: 0}
    for p in probes:
        counts[p.status] = counts.get(p.status, 0) + 1
    lines = [
        "# Live Data Source Probe",
        "",
        f"- Time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- Summary: **{counts[PASS]} PASS / {counts[SKIP]} SKIP / {counts[FAIL]} FAIL**",
        "",
        "| Source | Dialect | Target | Status | Detail |",
        "|---|---|---|---|---|",
    ]
    for p in probes:
        detail = p.detail.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {p.name} | {p.dialect} | `{p.target}` | {p.status} | {detail} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    ap = argparse.ArgumentParser(description="Probe live data sources")
    ap.add_argument("--env-file", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()

    env_file = _load_env_file(args.env_file)
    sources = _configured_sources(env_file)
    if not sources:
        probes = [Probe("none", "-", "-", SKIP,
                        "未配置 DATA_DB_URL/DATA_SOURCES 或 live 测试环境变量")]
    else:
        probes = [_probe_one(name, url, dialect) for name, url, dialect in sources]
    md = render_markdown(probes)
    print(md)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md, encoding="utf-8")
        print(f"[report] -> {p}")
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps([asdict(x) for x in probes], ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print(f"[json] -> {p}")
    return 1 if any(p.status == FAIL for p in probes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
