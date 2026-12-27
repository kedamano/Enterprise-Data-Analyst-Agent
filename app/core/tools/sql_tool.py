"""``sql_query`` tool – read-only SQL execution against the enterprise data store.

Safety:
* When ``sql_readonly`` is enabled (default) any DML/DDL keyword aborts the call.
* **文件读写 / 存储过程 / 锁表 / DoS 原语一律拒绝**（与 ``sql_readonly`` 无关）：
  ``INTO OUTFILE``·``LOAD_FILE`` 能读写**服务器文件系统**，``CALL`` 可任意写，
  ``SLEEP``/``BENCHMARK`` 可耗尽资源——这些都不是"查询数据"，必须在工具边界拦死。
* 匹配前先**去注释 + 折叠空白**，防止 ``INTO/*x*/OUTFILE`` 这类拆分绕过；
  MySQL 可执行注释 ``/*!...*/`` 直接拒绝（其内容会被真实执行）。
* Only a single statement is permitted.
* Result rows are capped to ``sql_max_rows``.
* Uses SQLAlchemy so the same code works across sqlite / postgres / mysql.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import Any

from sqlalchemy import event

from ...config import get_settings
from .dbguard import data_source_error

_FORBIDDEN = (
    r"\b(DROP|DELETE|UPDATE|INSERT|TRUNCATE|ALTER|CREATE|GRANT|REVOKE|MERGE|REPLACE|ATTACH|PRAGMA)\b"
)
_FORBIDDEN_RE = re.compile(_FORBIDDEN, re.IGNORECASE)
_MULTI_STMT_RE = re.compile(r";\s*\S")

# 表达式位置的文件/DoS 原语：只要出现就拒（不受 sql_readonly 开关影响）
_SIDE_EFFECT_EXPR_RE = re.compile(
    r"("
    r"\bINTO\s+(OUTFILE|DUMPFILE)\b"      # MySQL：结果写服务器文件（任意文件写）
    r"|\bLOAD_FILE\s*\("                  # MySQL：读服务器任意文件
    r"|\bSLEEP\s*\("                      # 资源耗尽
    r"|\bBENCHMARK\s*\("                  # 资源耗尽
    r"|\bINTO\s+@"                        # 变量赋值
    r")",
    re.IGNORECASE,
)
# **语句首**的副作用语句（放在语句首匹配，避免误杀名为 call/handler 的列）
_SIDE_EFFECT_STMT_RE = re.compile(
    r"^("
    r"CALL\b"                             # 存储过程：可任意写
    r"|EXECUTE\b"                         # 预处理语句执行
    r"|HANDLER\b"                         # MySQL：绕过 SQL 层直接读
    r"|(UN)?LOCK\s+TABLES?\b"             # 锁表：阻塞他人
    r"|LOAD\s+DATA\b"                     # MySQL：批量导入
    r"|SET\s+(GLOBAL|SESSION|LOCAL|NAMES|PASSWORD|TRANSACTION|AUTOCOMMIT|@)"
    r")",
    re.IGNORECASE,
)
# MySQL 版本注释：`/*!50000 ... */` 的内容会被服务端**真实执行**，直接拒绝
_MYSQL_EXEC_COMMENT_RE = re.compile(r"/\*!")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT_RE = re.compile(r"(?:--[^\n]*)|(?:^|\s)#[^\n]*")
_WS_RE = re.compile(r"\s+")

# 语句级超时上限（§22 ToolSpec.timeout_s 同源；防止 LLM 传入超大值）
_MAX_TIMEOUT_S = 120


def _normalize_sql(sql: str) -> str:
    """去注释 + 折叠空白后的文本，仅用于**模式匹配**（不用于执行）。

    ``INTO/*x*/OUTFILE``、``INTO \\n OUTFILE`` 这类拆分写法会让朴素正则漏检，
    归一化后统一按"单词流"匹配。
    """
    s = _BLOCK_COMMENT_RE.sub(" ", sql)
    s = _LINE_COMMENT_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


def guard_readonly_sql(sql: str) -> str | None:
    """只读守卫（E4/01 抽出共享）：返回错误信息，或 None 表示放行。

    ``dataset_profile`` 画像 SQL 结果集时复用同一守卫，避免两处规则漂移。
    """
    # MySQL 可执行注释优先拦（其内容会被真实执行，任何开关下都不放行）
    if _MYSQL_EXEC_COMMENT_RE.search(sql):
        return "只读模式禁止执行（检测到 MySQL 可执行注释 /*!...*/）"

    norm = _normalize_sql(sql)
    if get_settings().sql_readonly and _FORBIDDEN_RE.search(norm):
        return "只读模式禁止写操作 (DROP/DELETE/UPDATE/INSERT/...)"
    if _SIDE_EFFECT_EXPR_RE.search(norm) or _SIDE_EFFECT_STMT_RE.search(norm):
        return ("只读模式禁止文件读写/存储过程/锁表等副作用语句 "
                "(INTO OUTFILE/LOAD_FILE/LOAD DATA/CALL/EXECUTE/HANDLER/LOCK TABLES/SLEEP/...)")
    if _MULTI_STMT_RE.search(norm):
        return "一次仅允许执行单条语句"
    return None


def run(params: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    sql = (params.get("sql") or "").strip()
    if not sql:
        return {"ok": False, "error": "缺少 sql 参数", "rows": []}

    src_err = data_source_error()
    if src_err:  # 缺库必须响亮失败，绝不静默创建空 SQLite 文件
        return {"ok": False, "error": src_err, "rows": []}

    guard_err = guard_readonly_sql(sql)
    if guard_err:
        return {"ok": False, "error": guard_err, "rows": []}

    # AUTH/01：用户级数据权限（表白名单 / 列黑名单 / 行过滤）——在**执行前**确定性拦下
    principal = None
    try:
        from ..security.auth import current_principal
        from ..security.data_guard import apply_row_filters, guard_sql

        principal = current_principal()
        perm_err = guard_sql(sql, principal)
        if perm_err:
            return {"ok": False, "error": perm_err, "error_class": "NON_RETRYABLE", "rows": []}
        sql, _filtered = apply_row_filters(sql, principal)
    except Exception:
        pass  # 鉴权层故障不得让查询崩掉（guard_sql 内部已 fail-open 于匿名）

    # P0-2：SQL AST 校验（正则层拦不掉的对抗形态：注释拆关键字 / 藏表/列的绕过）。
    # 工具层**没有 AgentState / schema 上下文**，所以这里只启用能确定性判定的项：
    #   - 语句类型（仅 SELECT）
    #   - 注释拆分关键字（SEL/**/ECT）
    #   - 表名白名单（principal.allowed_tables，有则判、无则跳过）
    # 列白名单 / 行过滤列 / join 白名单：工具层拿不到 schema，且 data_guard 已有
    # 服务端强制（黑名单列、行过滤注入、join 由执行器保证）→ **不在此重复判定**，
    # 避免把「能跑且已被强制过滤」的 SQL 打回（fail-soft 优先）。完整判定见
    # `sql_ast_guard.check_sql` 及其单元测试。
    try:
        from ..agents.data_analyst.sql_ast_guard import check_sql, format_ast_error

        allow_tables = None
        join_pairs = None
        if principal is not None:
            if principal.allowed_tables:
                allow_tables = set(str(t) for t in principal.allowed_tables)
            if getattr(principal, "allowed_joins", None):
                join_pairs = dict(getattr(principal, "allowed_joins"))
        ast_ok, ast_violations, _detail = check_sql(
            sql,
            {},
            engine=settings.data_db_dialect,
            allowed_tables=allow_tables,
            allow_columns=None,
            row_filter_columns=None,
            allowed_joins=join_pairs,
        )
        if not ast_ok:
            return {
                "ok": False,
                "error": format_ast_error(sql, {}, ast_violations,
                                          engine=settings.data_db_dialect),
                "error_class": "NON_RETRYABLE",
                "rows": [],
            }
    except Exception:
        pass  # AST 层故障同样 fail-open：交给下方执行与既有守卫兜底

    try:
        from sqlalchemy import create_engine, text
    except ImportError as exc:  # pragma: no cover
        return {"ok": False, "error": f"sqlalchemy 未安装: {exc}", "rows": []}

    # §22/§23：语句级超时（默认 30s，对应 ToolSpec.timeout_s；归 RETRYABLE）
    timeout_s = int(params.get("timeout_seconds", 30) or 30)
    # E7/01：按命名源取 DSN（不传 = 主源，行为不变）；未知源给出可读错误
    try:
        from .datasource import resolve_source

        db_url, _dialect = resolve_source(params.get("source"))
    except KeyError as exc:
        return {"ok": False, "error": str(exc).strip("'"), "rows": []}
    limit = settings.sql_max_rows
    try:
        from .adapters import execute_query

        adapted = execute_query(db_url, _dialect, sql, timeout_s=timeout_s, max_rows=limit)
        if adapted is not None:
            return adapted
    except Exception as exc:
        return {"ok": False, "error": f"数据源适配器失败: {exc}", "rows": []}
    engine = _get_engine(db_url, timeout_s)

    # ATTACH/01：若该 session 有用户上传的附件表，把边车库挂到连接的 ``upload`` 库。
    # 注意：ATTACH 是 DDL 类语句，会触发只读守卫，所以**不能**拼进用户的 SQL；
    # 改为在连接建立后用独立语句执行 —— 用户 SQL 仍然走完整守卫。
    attach_sql = ""
    try:
        from ..attachments import attach_clause
        attach_sql = attach_clause(params.get("_session_id")) or ""
    except Exception:
        attach_sql = ""

    lowered = sql.rstrip().rstrip(";").lower()
    if "limit" not in lowered:
        sql = f"{sql.rstrip().rstrip(';')} LIMIT {limit}"

    started = time.time()
    try:
        with engine.connect() as conn:
            # G3：数据库侧行级权限（第二道防线）。应用层的 apply_row_filters 已在
            # 上面拼过 WHERE，但那是**唯一**防线；RLS 让数据库自己拒绝越权行，
            # 不依赖应用代码正确。方言不支持时如实标注，不假装支持。
            rls_state = "not_applied"
            rls_detail = ""
            rls_views: dict[str, str] = {}
            try:
                from ...core.security.auth import current_principal
                from ...infrastructure.database import rls as rls_mod

                principal = current_principal()
                _d = str(_dialect or "").strip().lower()
                if _d in rls_mod._PG:
                    rls_res = rls_mod.apply_rls(conn, principal, _dialect)
                    rls_state = rls_res.get("state", "unknown")
                    rls_detail = str(rls_res.get("detail") or rls_res.get("error") or "")
                elif _d in rls_mod._MYSQL:
                    # MySQL：无原生 RLS。按 principal 选**过滤视图**（视图体写死谓词），
                    # 越权行根本不可见 —— 等价于 RLS 的效果（实测 MySQL 8.0.26）。
                    plan = rls_mod.mysql_rls_plan(principal)
                    if plan:
                        ensured = rls_mod.ensure_mysql_views(engine, principal, dialect=_dialect)
                        if ensured.get("state") == "applied":
                            rls_views = ensured.get("views") or plan
                            rls_state = "applied"
                            rls_detail = f"MySQL 视图隔离：{len(rls_views)} 张表改用过滤视图"
                        else:
                            rls_views = {}
                            rls_state = "degraded"
                            rls_detail = str(ensured.get("error") or ensured.get("detail")
                                             or "MySQL 过滤视图不可用")
                    else:
                        rls_state = "not_applied"
                else:
                    rls_state = "not_supported"
                    rls_detail = f"{_dialect or 'unknown'} 无行级权限机制；仅应用层过滤生效"
            except Exception as exc:
                # RLS 故障**不能**让查询静默放行：标注 degraded，查询仍走应用层过滤
                rls_state = "degraded"
                rls_detail = f"{type(exc).__name__}: {exc}"
                logger.warning("RLS 接入异常（已降级）: %s", exc)

            # 内部 attach：仅挂载边车库，语句由服务端构造（非用户输入），安全；
            # 用户 SQL 随后照常执行（守卫已在前面把关）
            if attach_sql:
                try:
                    conn.execute(text(attach_sql))
                except Exception:
                    pass  # 已挂载或路径不可用都不应阻断主查询
            # MySQL RLS：把语句里的表名换成对应的过滤视图（越权行不可见）
            if rls_views:
                for tbl, view in rls_views.items():
                    sql = _swap_table_for_view(sql, tbl, view)
            result = conn.execute(text(sql))
            columns = list(result.keys())
            rows = [dict(zip(columns, row)) for row in result.fetchall()]
        out = {
            "ok": True,
            "columns": columns,
            "row_count": len(rows),
            "rows": rows,
            "execution_time_ms": int((time.time() - started) * 1000),
        }
        # RLS 状态如实回传（降级要可见，不许静默放行）
        if rls_state and rls_state != "not_applied":
            out["rls"] = rls_state
            if rls_detail:
                out["rls_detail"] = rls_detail[:300]
            if rls_views:
                out["rls_views"] = rls_views
        return out
    except Exception as exc:  # surface DB errors to the Analyst, do not crash
        msg = str(exc)
        # progress handler 中止会被 SQLAlchemy 包装成 "interrupted"——还原超时语义，
        # 使错误分类器正确归为 RETRYABLE（§23: SQL Timeout → Retry）
        if "interrupted" in msg.lower():
            return {"ok": False, "error": f"查询超时 (statement timeout {timeout_s}s)", "rows": []}
        return {"ok": False, "error": msg, "rows": []}


# ARCH/06: Engine 缓存（按 DSN + timeout 缓存，LRU 淘汰，线程安全）
_ENGINE_CACHE: OrderedDict[str, Any] = OrderedDict()
_ENGINE_CACHE_LOCK = threading.Lock()
_ENGINE_CACHE_MAX = 8


def _get_engine(url: str, timeout_s: int):
    """获取缓存的 engine，如果不存在则创建。

    创建后上报连接池初始状态到 /metrics。
    """
    key = f"{url}|{timeout_s}"
    with _ENGINE_CACHE_LOCK:
        if key in _ENGINE_CACHE:
            _ENGINE_CACHE.move_to_end(key)
            return _ENGINE_CACHE[key]
    engine = _build_engine(url, timeout_s)
    _report_pool_stats(engine, url)
    with _ENGINE_CACHE_LOCK:
        _ENGINE_CACHE[key] = engine
        if len(_ENGINE_CACHE) > _ENGINE_CACHE_MAX:
            _ENGINE_CACHE.popitem(last=False)
    return engine


def _clear_engine_cache() -> None:
    """清空 engine 缓存（测试用）。"""
    with _ENGINE_CACHE_LOCK:
        _ENGINE_CACHE.clear()


def _build_engine(url: str, timeout_s: int):
    """Create the engine with a *statement-level* timeout enforced.

    * SQLite: a progress handler aborts the query once the deadline passes
    (SQLite has no native query timeout).
    * PostgreSQL: ``statement_timeout`` via connection options.
    """
    timeout = max(1, min(int(timeout_s), _MAX_TIMEOUT_S))
    from sqlalchemy import create_engine
    _pool_kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if not url.startswith("sqlite"):
        _pool_kwargs.update(pool_size=10, max_overflow=20, pool_recycle=1800)
    if url.startswith("sqlite"):
        engine = create_engine(url, **_pool_kwargs)

        @event.listens_for(engine, "connect")
        def _install_progress_handler(dbapi_conn, _record):
            # 注意：deadline 必须在**每次语句执行前**刷新，不能在 connect 时定死。
            # 引擎是缓存复用的，旧连接的 deadline 会随时间过期 —— 一旦过期，
            # 该连接上的**每条**查询都会在第一次 progress 回调里立刻抛超时
            # （实测 frozen 回放第二轮 tool_fail 由 0 变 1，全部报 statement timeout）。
            state = {"deadline": None}

            def _arm() -> None:
                state["deadline"] = time.monotonic() + timeout

            def _check() -> None:
                deadline = state["deadline"]
                if deadline is not None and time.monotonic() > deadline:
                    raise sqlite3.OperationalError(
                        f"查询超时 (statement timeout {timeout}s)")

            dbapi_conn.set_progress_handler(_check, 5000)
            # 每次 begin 重新武装（连接可能来自池、已被用过多次）
            event.listen(engine, "begin", lambda _c: _arm())
            _arm()
        return engine
    # PostgreSQL / 其他方言
    connect_args = {"options": f"-c statement_timeout={timeout * 1000}"} \
        if url.startswith("postgres") else {}
    return create_engine(url, connect_args=connect_args, **_pool_kwargs)


def _swap_table_for_view(sql: str, table: str, view: str) -> str:
    """把 SQL 里的表名换成对应的 RLS 视图名（MySQL 路径）。

    只替换**作为表名出现**的位置（`FROM`/`JOIN` 之后），避免误改列名或字符串字面量。
    找不到表名时原样返回（不猜）。
    """
    import re as _re

    pat = _re.compile(
        r"(\b(?:FROM|JOIN)\s+)([`\"]?)" + _re.escape(table) + r"\2",
        _re.IGNORECASE,
    )
    new, n = pat.subn(lambda m: f"{m.group(1)}{m.group(2)}{view}{m.group(2)}", sql)
    return new if n else sql


def _report_pool_stats(engine: Any, url: str) -> None:
    """上报 SQLAlchemy 连接池状态到 /metrics。"""
    try:
        pool = engine.pool
        size = float(pool.size()) if hasattr(pool, "size") else 0.0
        active = float(pool.checkedout()) if hasattr(pool, "checkedout") else 0.0
        waiters = float(pool.overflow()) if hasattr(pool, "overflow") else 0.0
        from ...infrastructure.observability.metrics import report_db_pool
        report_db_pool(size, active, waiters)
    except Exception:
        pass
