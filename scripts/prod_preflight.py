"""Production preflight for Enterprise Data Analyst Agent.

Runs a deterministic checklist against a live deployment (and the local env)
before exposing it to users. It never prints secrets and never mutates data.

Usage::

    python scripts/prod_preflight.py --base-url http://127.0.0.1:8000 \
        --api-key "$API_KEY" --env-file .env --out docs/progress/prod-preflight.md

Exit codes: 0 = no FAIL, 1 = at least one FAIL, 2 = --strict and a WARN exists.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


@dataclass
class Check:
    name: str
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


def _truthy(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _http(method: str, url: str, *, headers: dict[str, str] | None = None,
          body: dict[str, Any] | None = None, timeout: float = 30.0) -> tuple[int, str, dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers or {})
    except Exception as exc:
        return 0, f"{type(exc).__name__}: {exc}", {}


def _json(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _tcp(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _host_port(url: str, default_port: int) -> tuple[str, int] | None:
    try:
        parsed = urllib.parse.urlparse(url)
        if not parsed.hostname:
            return None
        return parsed.hostname, int(parsed.port or default_port)
    except Exception:
        return None


def _check_env(env_file: dict[str, str]) -> list[Check]:
    checks: list[Check] = []
    mock = _truthy(_env(env_file, "MOCK_LLM", "false"))
    key = _env(env_file, "LLM_API_KEY", "")
    if mock:
        checks.append(Check("env.llm_real", FAIL, "MOCK_LLM=true：生产不能跑 Mock 模型"))
    elif not key:
        checks.append(Check("env.llm_real", FAIL, "LLM_API_KEY 为空：无法调用真实模型"))
    else:
        checks.append(Check("env.llm_real", PASS, "MOCK_LLM=false 且 LLM_API_KEY 已配置"))

    if _truthy(_env(env_file, "LLM_NO_FALLBACK", "false")):
        checks.append(Check("env.no_fallback", PASS, "LLM_NO_FALLBACK=true：失败不会静默降级"))
    else:
        checks.append(Check("env.no_fallback", WARN,
                            "LLM_NO_FALLBACK 未开启：上游故障会降级为 Mock（响应会标记 degraded）"))

    auth_enabled = _truthy(_env(env_file, "AUTH_ENABLED", "false"))
    if auth_enabled:
        has_key = bool(_env(env_file, "AUTH_KEYS", "").strip())
        user_auth = _truthy(_env(env_file, "USER_AUTH_ENABLED", "false"))
        if has_key or user_auth:
            checks.append(Check("env.auth", PASS, "AUTH_ENABLED=true 且已配置身份来源"))
        else:
            checks.append(Check("env.auth", FAIL,
                                "AUTH_ENABLED=true 但 AUTH_KEYS/USER_AUTH_ENABLED 均未配置（会 503）"))
    else:
        checks.append(Check("env.auth", WARN,
                            "AUTH_ENABLED=false：匿名全权限，公网暴露前必须加网关鉴权"))

    for name, label in (("REDIS_URL", "Redis"), ("POSTGRES_DSN", "PostgreSQL"),
                        ("MILVUS_HOST", "Milvus"), ("MILVUS_URI", "Milvus")):
        if _env(env_file, name, "").strip():
            checks.append(Check(f"env.middleware.{name}", PASS, f"{label} 已配置"))
            break
    else:
        checks.append(Check("env.middleware", WARN,
                            "未配置 Redis/PG/Milvus：单副本可用，多副本会话/记忆不共享"))

    data_db = _env(env_file, "DATA_DB_URL", "").strip()
    data_sources = _env(env_file, "DATA_SOURCES", "").strip()
    if data_db.startswith("sqlite"):
        checks.append(Check("env.datasource", WARN,
                            "DATA_DB_URL 指向 SQLite：生产建议接真实企业库（MySQL/PG）"))
    elif not data_db and not data_sources:
        checks.append(Check("env.datasource", WARN,
                            "未配置 DATA_DB_URL/DATA_SOURCES：默认使用 SQLite 样例库"))
    else:
        checks.append(Check("env.datasource", PASS, "已配置非 SQLite 主源或命名源"))
    return checks


def _check_health(base: str, label: str = "primary") -> tuple[list[Check], dict[str, Any]]:
    checks: list[Check] = []
    status, text, _ = _http("GET", f"{base}/api/v1/health", timeout=15)
    body = _json(text)
    if status != 200:
        checks.append(Check(f"http.{label}.health", FAIL, f"HTTP {status}: {text[:200]}"))
        return checks, body
    checks.append(Check(f"http.{label}.health", PASS, "HTTP 200"))
    if body.get("status") == "ok":
        checks.append(Check(f"http.{label}.status", PASS, "status=ok"))
    else:
        checks.append(Check(f"http.{label}.status", FAIL, f"status={body.get('status')!r}"))
    if body.get("llm_mode") == "real":
        checks.append(Check(f"http.{label}.llm_mode", PASS, "llm_mode=real"))
    else:
        checks.append(Check(f"http.{label}.llm_mode", FAIL,
                            f"llm_mode={body.get('llm_mode')!r}（期望 real）"))
    if body.get("llm_degraded"):
        checks.append(Check(f"http.{label}.llm_degraded", FAIL,
                            f"已发生 LLM 降级：{body.get('llm_last_error') or body.get('llm_degraded_stages')}"))
    else:
        checks.append(Check(f"http.{label}.llm_degraded", PASS, "无 LLM 降级"))
    kb = body.get("knowledge_backend")
    if kb == "sqlite_fallback":
        checks.append(Check(f"http.{label}.knowledge", FAIL,
                            f"声明 Milvus 但回退 SQLite：{body.get('milvus_error')}"))
    elif kb in ("milvus", "sqlite"):
        checks.append(Check(f"http.{label}.knowledge", PASS, f"knowledge_backend={kb}"))
    else:
        checks.append(Check(f"http.{label}.knowledge", WARN, f"knowledge_backend={kb!r}"))
    budget = body.get("budget_backend")
    if budget in ("ok", "sqlite", "redis", "postgres", "memory"):
        checks.append(Check(f"http.{label}.budget", PASS, f"budget_backend={budget}"))
    else:
        checks.append(Check(f"http.{label}.budget", FAIL,
                            f"budget_backend={budget!r} error={body.get('budget_error')}"))
    data_source = str(body.get("data_source") or "")
    if data_source.startswith("sqlite"):
        checks.append(Check(f"http.{label}.datasource", WARN,
                            f"服务当前主源为 SQLite：{data_source}"))
    elif data_source:
        checks.append(Check(f"http.{label}.datasource", PASS, "主源不是 SQLite"))
    return checks, body


def _check_llm_probe(base: str) -> list[Check]:
    status, text, _ = _http("GET", f"{base}/api/v1/health/llm", timeout=30)
    body = _json(text)
    if status != 200:
        return [Check("http.llm_probe", FAIL, f"HTTP {status}: {text[:200]}")]
    if body.get("reachable") is True:
        return [Check("http.llm_probe", PASS,
                      f"reachable=true model={body.get('model')} latency_ms={body.get('latency_ms')}")]
    return [Check("http.llm_probe", FAIL,
                  f"reachable=false model={body.get('model')} error={body.get('error')}")]


def _check_datasources(base: str, api_key: str) -> list[Check]:
    headers = {"X-API-Key": api_key} if api_key else {}
    status, text, _ = _http("GET", f"{base}/api/v1/datasources", headers=headers, timeout=15)
    body = _json(text)
    if status != 200:
        return [Check("http.datasources", FAIL, f"HTTP {status}: {text[:200]}")]
    sources = body.get("sources") or []
    if not sources:
        return [Check("http.datasources", FAIL, "未配置任何数据源")]
    leaked = []
    for src in sources:
        url = str(src.get("url") or "")
        if re.search(r"://[^:/?#]+:[^@/?#]+@", url) and ":***@" not in url:
            leaked.append(str(src.get("name")))
    if leaked:
        return [Check("http.datasources", FAIL, f"DSN 未脱敏：{leaked}")]
    return [Check("http.datasources", PASS, f"{len(sources)} 个数据源，DSN 已脱敏")]


def _check_metrics(base: str) -> list[Check]:
    status, text, _ = _http("GET", f"{base}/metrics", timeout=15)
    if status != 200:
        return [Check("http.metrics", FAIL, f"HTTP {status}: {text[:200]}")]
    if "http_requests_total" not in text:
        return [Check("http.metrics", WARN, "HTTP 200 但缺少 http_requests_total 指标")]
    return [Check("http.metrics", PASS, "Prometheus 文本可抓取，含 http_requests_total")]


def _check_auth(base: str, api_key: str, env_file: dict[str, str]) -> list[Check]:
    if not _truthy(_env(env_file, "AUTH_ENABLED", "false")):
        return [Check("auth.protected", WARN, "AUTH_ENABLED=false：跳过受保护端点鉴权验证")]
    status, text, _ = _http("GET", f"{base}/api/v1/datasources", timeout=15)
    if status not in (401, 403):
        return [Check("auth.protected", FAIL,
                      f"未带凭据访问受保护端点返回 HTTP {status}（期望 401/403）")]
    if not api_key:
        return [Check("auth.protected", WARN,
                      "未提供 --api-key：已验证匿名被拒，但未验证有效凭据可通过")]
    status2, text2, _ = _http("GET", f"{base}/api/v1/datasources",
                              headers={"X-API-Key": api_key}, timeout=15)
    if status2 != 200:
        return [Check("auth.protected", FAIL,
                      f"带 X-API-Key 访问受保护端点返回 HTTP {status2}: {text2[:200]}")]
    return [Check("auth.protected", PASS, "匿名 401/403，有效 X-API-Key 200")]


def _check_analyze(base: str, api_key: str, timeout: float) -> list[Check]:
    headers = {"X-API-Key": api_key} if api_key else {}
    sid = f"preflight_{int(time.time())}"
    status, text, _ = _http(
        "POST", f"{base}/api/v1/chat/analyze", headers=headers,
        body={"query": "按区域汇总营收，找出营收最高的区域", "session_id": sid},
        timeout=timeout,
    )
    body = _json(text)
    if status != 200:
        return [Check("http.analyze", FAIL, f"HTTP {status}: {text[:300]}")]
    state = str(body.get("status") or "")
    if state not in ("FINISH", "CLARIFY"):
        return [Check("http.analyze", FAIL, f"status={state!r}（期望 FINISH/CLARIFY）")]
    if body.get("degraded") or body.get("llm_fallbacks"):
        return [Check("http.analyze", FAIL,
                      f"分析发生 LLM 降级：{body.get('llm_fallbacks') or body.get('degraded')}")]
    return [Check("http.analyze", PASS,
                  f"status={state} report_len={len(str(body.get('report') or ''))}")]


def _check_middleware(env_file: dict[str, str]) -> list[Check]:
    checks: list[Check] = []
    redis_url = _env(env_file, "REDIS_URL", "").strip()
    if redis_url:
        hp = _host_port(redis_url, 6379)
        if hp and _tcp(*hp):
            checks.append(Check("middleware.redis", PASS, f"{hp[0]}:{hp[1]} 可达"))
        else:
            checks.append(Check("middleware.redis", FAIL, f"Redis 不可达：{hp}"))
    pg = _env(env_file, "POSTGRES_DSN", "").strip()
    if pg:
        hp = _host_port(pg, 5432)
        if hp and _tcp(*hp):
            checks.append(Check("middleware.postgres", PASS, f"{hp[0]}:{hp[1]} 可达"))
        else:
            checks.append(Check("middleware.postgres", FAIL, f"PostgreSQL 不可达：{hp}"))
    milvus_host = _env(env_file, "MILVUS_HOST", "").strip()
    milvus_port = int(_env(env_file, "MILVUS_PORT", "19530") or 19530)
    milvus_uri = _env(env_file, "MILVUS_URI", "").strip()
    if milvus_host:
        if _tcp(milvus_host, milvus_port):
            checks.append(Check("middleware.milvus", PASS, f"{milvus_host}:{milvus_port} 可达"))
        else:
            checks.append(Check("middleware.milvus", FAIL,
                                f"Milvus 不可达：{milvus_host}:{milvus_port}"))
    elif milvus_uri:
        hp = _host_port(milvus_uri, 19530)
        if hp and _tcp(*hp):
            checks.append(Check("middleware.milvus", PASS, f"{hp[0]}:{hp[1]} 可达"))
        else:
            checks.append(Check("middleware.milvus", FAIL, f"Milvus 不可达：{hp}"))
    return checks


def render_markdown(checks: list[Check], base: str) -> str:
    counts = {PASS: 0, WARN: 0, FAIL: 0}
    for c in checks:
        counts[c.status] = counts.get(c.status, 0) + 1
    lines = [
        "# Production Preflight Report",
        "",
        f"- Target: `{base}`",
        f"- Time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- Summary: **{counts[PASS]} PASS / {counts[WARN]} WARN / {counts[FAIL]} FAIL**",
        "",
        "| Check | Status | Detail |",
        "|---|---|---|",
    ]
    for c in checks:
        detail = c.detail.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {c.name} | {c.status} | {detail} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    ap = argparse.ArgumentParser(description="Production preflight for EDAA")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--replica-url", action="append", default=[],
                    help="额外副本 URL（可重复）；每个副本至少检查 /health")
    ap.add_argument("--api-key", default=os.environ.get("API_KEY", ""))
    ap.add_argument("--env-file", default=None)
    ap.add_argument("--skip-analyze", action="store_true")
    ap.add_argument("--analyze-timeout", type=float, default=180.0)
    ap.add_argument("--out", default=None, help="写 Markdown 报告")
    ap.add_argument("--json-out", default=None, help="写 JSON 结果")
    ap.add_argument("--strict", action="store_true", help="WARN 也视为失败（退出码 2）")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    env_file = _load_env_file(args.env_file)
    checks: list[Check] = []
    checks.extend(_check_env(env_file))
    primary_checks, _body = _check_health(base, "primary")
    checks.extend(primary_checks)
    checks.extend(_check_llm_probe(base))
    checks.extend(_check_datasources(base, args.api_key))
    checks.extend(_check_metrics(base))
    checks.extend(_check_auth(base, args.api_key, env_file))
    checks.extend(_check_middleware(env_file))
    for url in args.replica_url:
        replica = url.rstrip("/")
        rchecks, _ = _check_health(replica, f"replica:{replica}")
        checks.extend(rchecks)
    if not args.skip_analyze:
        checks.extend(_check_analyze(base, args.api_key, args.analyze_timeout))
    else:
        checks.append(Check("http.analyze", WARN, "--skip-analyze：未做端到端分析冒烟"))

    md = render_markdown(checks, base)
    print(md)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md, encoding="utf-8")
        print(f"[report] -> {p}")
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps([asdict(c) for c in checks], ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print(f"[json] -> {p}")

    fails = [c for c in checks if c.status == FAIL]
    warns = [c for c in checks if c.status == WARN]
    if fails:
        return 1
    if args.strict and warns:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
