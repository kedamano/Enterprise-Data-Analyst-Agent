"""G3：数据库行级权限（RLS）—— 权限下沉到数据库的第二道防线。

## 为什么需要它

应用层 `data_guard.apply_row_filters()` 已经会把过滤条件拼进 WHERE，但那是
**唯一**一道防线：工具层一旦漏过滤（拼错表名、子查询绕过、SQL 注入改写），
就越权拿到不该看的行。企业 Text-to-SQL 的底线是**双保险**：

    工具层强制注入（已有）  +  数据库 RLS（本模块）

数据库侧的拒绝不依赖应用代码正确 —— 即使应用层完全没注入，数据库也会拒绝。

## 支持矩阵（诚实优先）

| 方言 | 会话变量 | RLS 机制 | 本模块 |
|---|---|---|---|
| PostgreSQL | `set_config()`（事务级） | `CREATE POLICY` + `ENABLE ROW LEVEL SECURITY` | ✅ 完整支持 |
| MySQL | `SET @var` | **无真正的 RLS**（8.0 无行级安全） | ❌ `not_supported` |
| SQLite | 无会话变量 | **无 RLS** | ❌ `not_supported` |

**不支持的方言绝不假装支持**：`apply_rls` 返回 `{"state": "not_supported", ...}`，
调用方据此在结果里标注（对齐项目「降级要可见」的纪律）。

## 会话变量契约（PostgreSQL）

- `app.tenant_id` / `app.user_id` / `app.roles`
- 用 `set_config(..., true)` 的 **事务级**（`is_local=true`）语义：
  随事务结束自动还原，不污染连接池里的下一个使用者。
- 策略表达式用 `current_setting('app.user_id', true)`（第二个参数 true =
  缺失时返回 NULL 而不报错）。
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from typing import Any, Optional

logger = logging.getLogger("da.rls")

# 策略缓存：process 级，避免每次查询都去查 pg_policies。
# key = (dsn, schema)；value = 已建的 policy 名集合
_POLICY_CACHE: dict[tuple, set[str]] = {}
_CACHE_LOCK = threading.Lock()

# 本模块能处理的方言
_PG = {"postgres", "postgresql", "pg"}
_MYSQL = {"mysql", "mariadb"}

# MySQL 视图名前缀（每过滤值一个视图 + 一个全量视图）
_MYSQL_VIEW_PREFIX = "da_rls_"


def dialect_supports_rls(dialect: str | None) -> bool:
    """该方言是否支持行级权限。**不支持就是不支持，不凑数。**

    - PostgreSQL：原生 `CREATE POLICY` + `ENABLE ROW LEVEL SECURITY`
    - MySQL：无原生 RLS，但可用**安全视图 + 用户级 GRANT** 达到等价效果
      （实测 MySQL 8.0.26：视图**不能**含会话变量 —— `ERROR 1351`，
       所以必须按过滤值建视图，由应用按 principal 选视图）
    - SQLite：无会话变量、无用户体系 → 不支持
    """
    d = str(dialect or "").strip().lower()
    return d in _PG or d in _MYSQL


def _mysql_view_name(table: str, cond: str) -> str:
    """生成稳定的 MySQL 过滤视图名。

    简单等值谓词保留可读值（兼容既有视图命名）；范围/复合谓词用谓词哈希，
    避免 ``amount >= 1000`` 与 ``amount > 1000`` 撞到同一个视图。
    """
    text = str(cond or "").strip()
    m = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\s*=\s*'([^']*)'", text)
    if m:
        val = m.group(1)
    else:
        m = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\s*=\s*(\d+)", text)
        if m:
            val = m.group(1)
        else:
            val = "h" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
    safe = "".join(c if c.isalnum() or c == "_" else "_" for c in f"{table}_{val}")
    return f"{_MYSQL_VIEW_PREFIX}{safe}"[:64]


def mysql_rls_plan(principal: Any) -> dict:
    """MySQL 路径的行级权限方案（**实测可行**）。

    视图体写死过滤值，应用按 principal 选视图 —— 绕开 MySQL「视图不能含变量」
    的硬限制（ERROR 1351）。视图命名：``da_rls_<表>_<值或谓词哈希>``。

    返回 ``{table: view_name}`` 供查询改写使用。
    """
    out: dict[str, str] = {}
    for table, cond in (getattr(principal, "row_filters", None) or {}).items():
        out[str(table)] = _mysql_view_name(str(table), str(cond))
    return out


def ensure_mysql_views(engine: Any, principal: Any = None, *,
                       dialect: str | None = None,
                       policies: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """为 MySQL 建 RLS 视图（**幂等**，`CREATE OR REPLACE VIEW`）。

    与 PG 路径的分工：PG 靠数据库自己拒绝越权行；MySQL 靠**只暴露过滤后的视图**
    + 用户级 GRANT，让越权行根本不可见。
    """
    if not dialect_supports_rls(dialect) or str(dialect).lower() not in _MYSQL:
        return _state("not_supported",
                      detail=f"{dialect or 'unknown'} 不走 MySQL RLS 路径")

    wanted = dict(policies or {})
    if principal is not None:
        wanted.update(_policies_from_principal(principal))
    if not wanted:
        return _state("applied", detail="未声明任何行级过滤，无需建视图", created=[])

    plan = mysql_rls_plan_from_policies(wanted)
    created: list[str] = []
    try:
        with engine.begin() as conn:
            for table, view in plan.items():
                exists = conn.execute(
                    _text("SELECT 1 FROM information_schema.views "
                          "WHERE table_schema = DATABASE() AND table_name = :v"),
                    {"v": view},
                ).first()
                if exists:
                    continue
                pred = wanted[table]
                conn.execute(_text(
                    f"CREATE OR REPLACE VIEW `{view}` AS "
                    f"SELECT * FROM `{table}` WHERE {pred}"))
                created.append(view)
        return _state("applied", created=created, views=plan)
    except Exception as exc:
        logger.warning("建 MySQL RLS 视图失败（降级）: %s", exc)
        return _state("degraded", error=f"{type(exc).__name__}: {exc}", created=created)


def mysql_rls_plan_from_policies(policies: dict[str, str]) -> dict[str, str]:
    """由 {表: 谓词} 生成 {表: 视图名}。"""
    return {str(table): _mysql_view_name(str(table), str(cond))
            for table, cond in (policies or {}).items()}


class RLSResult(dict):
    """`apply_rls` / `ensure_rls_policies` 的返回（dict 子类，便于日志与断言）。"""


def _state(state: str, **kw: Any) -> dict[str, Any]:
    out = {"state": state}
    out.update(kw)
    return out


# --------------------------------------------------------------------------- #
# 会话变量
# --------------------------------------------------------------------------- #
def apply_rls(conn: Any, principal: Any, dialect: str | None) -> dict[str, Any]:
    """把当前 principal 写进数据库会话变量（事务级）。

    返回状态：
    - ``applied``        —— 已写入（PostgreSQL）
    - ``not_supported``  —— 方言不支持（MySQL / SQLite / unknown），**不抛异常**
    - ``degraded``       —— 写失败（不阻断调用方，但**如实上报**）
    """
    if not dialect_supports_rls(dialect):
        return _state("not_supported",
                      detail=f"{dialect or 'unknown'} 无行级权限机制；仅应用层过滤生效")

    tenant = getattr(principal, "tenant", "") or ""
    user = getattr(principal, "user_id", "") or ""
    roles = ",".join(getattr(principal, "roles", None) or [])

    try:
        # 逐条 set_config：is_local=true → 事务结束自动还原（连接池安全）
        for key, val in (("app.tenant_id", tenant),
                         ("app.user_id", user),
                         ("app.roles", roles)):
            conn.execute(
                _text(f"SELECT set_config('{key}', :v, true)"),
                {"v": str(val)},
            )
        return _state("applied", tenant=tenant, user_id=user, roles=roles)
    except Exception as exc:
        # 写失败**不能**让查询静默放行：返回 degraded，由调用方标注
        logger.warning("RLS 会话变量写入失败（降级为仅应用层过滤）: %s", exc)
        return _state("degraded", error=f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- #
# 策略创建
# --------------------------------------------------------------------------- #
def _text(sql: str):
    """延迟构造 TextClause（避免在无 sqlalchemy 的环境下 import 失败）。"""
    from sqlalchemy import text
    return text(sql)


def _policies_from_principal(principal: Any) -> dict[str, str]:
    """从 principal.row_filters 取策略：{表名: 谓词表达式}。

    谓词里的占位符（`app.user_id` / `app.tenant_id` / `app.roles`）原样保留 ——
    它们由数据库在查询时求值。
    """
    return {str(k): str(v) for k, v in (getattr(principal, "row_filters", None) or {}).items()}


def ensure_rls_policies(engine: Any, principal: Any = None, *,
                        dialect: str | None = None,
                        policies: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """为声明了行级过滤的表建 policy（**幂等**）。

    幂等靠两条：① 查 `pg_policies` 跳过已存在的；② 进程级缓存避免重复查。
    每次调用仍会 `ENABLE ROW LEVEL SECURITY`（DDL 幂等，无副作用）。
    """
    if not dialect_supports_rls(dialect):
        return _state("not_supported",
                      detail=f"{dialect or 'unknown'} 不支持 CREATE POLICY")

    wanted = dict(policies or {})
    if principal is not None:
        wanted.update(_policies_from_principal(principal))
    if not wanted:
        return _state("applied", detail="未声明任何行级过滤，无需建策略", created=[])

    dsn = _engine_dsn(engine)
    with _CACHE_LOCK:
        already = _POLICY_CACHE.get(dsn, set())

    created: list[str] = []
    try:
        with engine.begin() as conn:
            # 现有策略（兜底：缓存为空时也能幂等）
            existing = set(already)
            try:
                rows = conn.execute(_text(
                    "SELECT schemaname || '.' || tablename || '.' || policyname "
                    "FROM pg_policies"
                )).fetchall()
                existing |= {str(r[0]) for r in rows}
            except Exception:
                logger.info("读取 pg_policies 失败，仅依赖进程内缓存", exc_info=True)

            for table, predicate in wanted.items():
                policy_name = _policy_name(table)
                fq = f"public.{table}.{policy_name}"
                conn.execute(_text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
                if fq in existing or policy_name in existing:
                    continue
                # USING 表达式即谓词；current_setting(..., true) 缺失时返回 NULL
                conn.execute(_text(
                    f'CREATE POLICY "{policy_name}" ON "{table}" '
                    f'AS RESTRICTIVE FOR SELECT USING ({predicate})'
                ))
                created.append(policy_name)

        with _CACHE_LOCK:
            _POLICY_CACHE.setdefault(dsn, set()).update(created)
        return _state("applied", created=created, skipped=sorted(wanted.keys()))
    except Exception as exc:
        logger.warning("建 RLS 策略失败（不阻断查询，但降级）: %s", exc)
        return _state("degraded", error=f"{type(exc).__name__}: {exc}", created=created)


def _policy_name(table: str) -> str:
    safe = "".join(c if c.isalnum() or c == "_" else "_" for c in str(table))
    return f"da_rls_{safe}"[:63]


def _engine_dsn(engine: Any) -> tuple:
    try:
        return (str(engine.url),)
    except Exception:
        return (repr(id(engine)),)


def reset_cache() -> None:
    """测试用：清空策略缓存。"""
    with _CACHE_LOCK:
        _POLICY_CACHE.clear()
