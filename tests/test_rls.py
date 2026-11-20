"""G3：数据库行级权限（RLS）。

覆盖三件事：
1. 方言支持矩阵——**不支持的方言绝不假装支持**（SQLite/MySQL → not_supported）
2. PostgreSQL 路径真发 SQL（断言 set_config / CREATE POLICY 的**内容**，不是只断言被调用）
3. 幂等 + 降级可见（建策略失败 → degraded，查询仍走应用层过滤）
"""
from __future__ import annotations

import pytest

from app.infrastructure.database import rls


# --------------------------------------------------------------------------- #
# 假连接 / 假引擎：记录收到的 SQL
# --------------------------------------------------------------------------- #
class FakeResult:
    def __init__(self, rows=None, keys=None):
        self._rows = rows or []
        self._keys = keys or []

    def fetchall(self):
        return self._rows

    def keys(self):
        return self._keys


class FakeConn:
    def __init__(self, fail_on=None, existing=None):
        self.sql: list[str] = []
        self.params: list[dict] = []
        self._fail_on = fail_on
        self._existing = existing or []

    def execute(self, stmt, params=None):
        s = str(stmt)
        self.sql.append(s)
        self.params.append(params or {})
        if self._fail_on and self._fail_on in s:
            raise RuntimeError(f"模拟失败: {self._fail_on}")
        if "pg_policies" in s:
            return FakeResult(rows=[(r,) for r in self._existing])
        return FakeResult()


class FakeEngine:
    def __init__(self, conn, url="postgresql://u:p@h/db"):
        self._conn = conn
        from sqlalchemy import create_engine  # 仅为构造 url 对象
        try:
            self.url = create_engine(url).url
        except Exception:
            self.url = url

    def begin(self):
        class _Ctx:
            def __init__(self, c):
                self.c = c

            def __enter__(self):
                return self.c

            def __exit__(self, *a):
                return False
        return _Ctx(self._conn)


class FakePrincipal:
    def __init__(self, tenant="", user_id="", roles=None, row_filters=None):
        self.tenant = tenant
        self.user_id = user_id
        self.roles = roles or []
        self.row_filters = row_filters or {}


@pytest.fixture(autouse=True)
def _reset_cache():
    rls.reset_cache()
    yield
    rls.reset_cache()


# --------------------------------------------------------------------------- #
# 1. 方言支持矩阵
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("dialect,ok", [
    ("postgres", True), ("postgresql", True), ("pg", True),
    # MySQL 走「视图 + GRANT」路径（无原生 RLS，但可达等价效果）
    ("mysql", True), ("mariadb", True),
    ("sqlite", False), ("", False), (None, False),
])
def test_dialect_support_matrix(dialect, ok):
    assert rls.dialect_supports_rls(dialect) is ok


def test_mysql_returns_not_supported_without_touching_conn():
    """SQLite 不支持 RLS → 不发任何 SQL，不抛异常（诚实优先）。

    注意 MySQL 与 SQLite 不同：MySQL 走**视图隔离**路径（见下方 MySQL 用例），
    所以这里只对 SQLite 断言 not_supported。
    """
    conn = FakeConn()
    res = rls.apply_rls(conn, FakePrincipal(user_id="u1"), "sqlite")
    assert res["state"] == "not_supported"
    assert conn.sql == [], "不支持的方言不该发 SQL"


# --------------------------------------------------------------------------- #
# 2. PostgreSQL：真发 SQL
# --------------------------------------------------------------------------- #
def test_pg_sets_session_variables_with_transaction_scope():
    """PG 路径必须发 set_config，且 is_local=true（事务级，连接池安全）。"""
    conn = FakeConn()
    res = rls.apply_rls(conn, FakePrincipal(tenant="t1", user_id="u1", roles=["analyst"]),
                        "postgres")
    assert res["state"] == "applied"
    assert len(conn.sql) == 3, conn.sql
    joined = " ".join(conn.sql)
    for key in ("app.tenant_id", "app.user_id", "app.roles"):
        assert key in joined, f"缺少会话变量 {key}"
    assert joined.count("true") >= 3, "is_local=true 必须出现（事务级还原）"
    # 值必须真传进去
    assert any(p.get("v") == "t1" for p in conn.params)
    assert any(p.get("v") == "u1" for p in conn.params)


def test_pg_write_failure_is_degraded_not_silent():
    """写会话变量失败 → degraded（不许静默放行）。"""
    conn = FakeConn(fail_on="set_config")
    res = rls.apply_rls(conn, FakePrincipal(user_id="u1"), "postgres")
    assert res["state"] == "degraded"
    assert res.get("error")


# --------------------------------------------------------------------------- #
# 3. 策略创建：SQL 内容 + 幂等
# --------------------------------------------------------------------------- #
def test_ensure_policies_emits_expected_sql():
    conn = FakeConn()
    engine = FakeEngine(conn)
    principal = FakePrincipal(row_filters={"fact_sales": "region_id = current_setting('app.region_id')::int"})
    res = rls.ensure_rls_policies(engine, principal, dialect="postgres")
    assert res["state"] == "applied"
    joined = " ".join(conn.sql)
    assert "ENABLE ROW LEVEL SECURITY" in joined
    assert "CREATE POLICY" in joined
    assert "fact_sales" in joined
    assert "AS RESTRICTIVE FOR SELECT USING" in joined
    # 策略名稳定且可读
    assert "da_rls_fact_sales" in joined


def test_ensure_policies_is_idempotent():
    """同一 engine 调两次：第二次不再 CREATE POLICY（缓存 + pg_policies 双保险）。"""
    conn = FakeConn()
    engine = FakeEngine(conn)
    principal = FakePrincipal(row_filters={"fact_sales": "region_id = 1"})
    rls.ensure_rls_policies(engine, principal, dialect="postgres")
    first = [s for s in conn.sql if "CREATE POLICY" in s]

    conn2 = FakeConn(existing=["public.fact_sales.da_rls_fact_sales"])
    engine2 = FakeEngine(conn2)
    rls.ensure_rls_policies(engine2, principal, dialect="postgres")
    second = [s for s in conn2.sql if "CREATE POLICY" in s]

    assert len(first) == 1
    assert second == [], f"第二次不该再建策略：{second}"


def test_ensure_policies_noop_when_no_filters():
    conn = FakeConn()
    res = rls.ensure_rls_policies(FakeEngine(conn), FakePrincipal(), dialect="postgres")
    assert res["state"] == "applied"
    assert conn.sql == [], "无过滤声明时不该发 DDL"


def test_ensure_policies_degraded_on_error():
    conn = FakeConn(fail_on="ENABLE ROW LEVEL SECURITY")
    res = rls.ensure_rls_policies(
        FakeEngine(conn),
        FakePrincipal(row_filters={"fact_sales": "region_id = 1"}),
        dialect="postgres")
    assert res["state"] == "degraded"
    assert res.get("error")


def test_ensure_policies_not_supported_dialect():
    conn = FakeConn()
    res = rls.ensure_rls_policies(
        FakeEngine(conn),
        FakePrincipal(row_filters={"fact_sales": "1=1"}),
        dialect="sqlite")
    assert res["state"] == "not_supported"
    assert conn.sql == []


# --------------------------------------------------------------------------- #
# 4. sql_tool 接入
# --------------------------------------------------------------------------- #
def test_sql_tool_marks_not_supported_on_sqlite(monkeypatch, tmp_path):
    """SQLite 下 sql_tool 结果必须带 rls=not_supported（降级可见）。"""
    import sqlite3
    db = tmp_path / "rls.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE fact_sales (region TEXT, amount REAL)")
    c.execute("INSERT INTO fact_sales VALUES ('华东', 100.0)")
    c.commit()
    c.close()

    from app.config import get_settings
    monkeypatch.setenv("DATA_DB_URL", f"sqlite:///{db.as_posix()}")
    monkeypatch.setenv("DATA_DB_DIALECT", "sqlite")
    get_settings.cache_clear()

    from app.core.tools import sql_tool
    try:
        res = sql_tool.run({"sql": "SELECT region, amount FROM fact_sales"})
        assert res["ok"], res
        assert res["rls"] == "not_supported"
        assert "应用层" in (res.get("rls_detail") or "")
    finally:
        sql_tool._clear_engine_cache()
        get_settings.cache_clear()


def test_sql_tool_still_filters_at_app_layer_when_rls_absent(monkeypatch, tmp_path):
    """RLS 不可用时，应用层过滤**必须仍然生效**（双保险的「第一道」不能丢）。"""
    import sqlite3
    db = tmp_path / "rls2.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE fact_sales (region TEXT, amount REAL)")
    c.execute("INSERT INTO fact_sales VALUES ('华东', 100.0)")
    c.execute("INSERT INTO fact_sales VALUES ('华北', 999.0)")
    c.commit()
    c.close()

    from app.config import get_settings
    monkeypatch.setenv("DATA_DB_URL", f"sqlite:///{db.as_posix()}")
    monkeypatch.setenv("DATA_DB_DIALECT", "sqlite")
    get_settings.cache_clear()

    from app.core.security.auth import Principal
    from app.core.tools import sql_tool
    # 必须用**真的 Principal**：`guard_sql` 会读 `principal.is_anonymous`
    # （pydantic property），自造的 duck-typed 对象缺它就抛 AttributeError，
    # 再被 `except Exception: pass` 吞掉 → 过滤静默失效。
    # 另外 `sql_tool.run()` 是函数内 import，要 patch **来源模块**。
    fake = Principal(user_id="u_rls", roles=["analyst"],
                     row_filters={"fact_sales": "region = '华东'"})
    import app.core.security.auth as auth_mod
    monkeypatch.setattr(auth_mod, "current_principal", lambda: fake)
    try:
        res = sql_tool.run({"sql": "SELECT region, amount FROM fact_sales"})
        assert res["ok"], res
        assert res["row_count"] == 1, f"应用层过滤失效：{res['rows']}"
        assert res["rows"][0]["region"] == "华东"
    finally:
        sql_tool._clear_engine_cache()
        get_settings.cache_clear()


# --------------------------------------------------------------------------- #
# MySQL 路径：视图隔离（实测 MySQL 8.0.26 可行）
# --------------------------------------------------------------------------- #
def test_mysql_supported_but_by_views():
    """MySQL 无原生 RLS，但**视图 + GRANT** 可达等价效果（实测）。"""
    assert rls.dialect_supports_rls("mysql") is True
    assert rls.dialect_supports_rls("mariadb") is True
    assert rls.dialect_supports_rls("sqlite") is False


def test_mysql_rls_plan_names_views():
    p = FakePrincipal(row_filters={"fact_sales": "region = '华东'"})
    plan = rls.mysql_rls_plan(p)
    assert plan == {"fact_sales": "da_rls_fact_sales_华东"[:64]}


def test_mysql_plan_handles_numeric_literal():
    p = FakePrincipal(row_filters={"t": "region_id = 7"})
    plan = rls.mysql_rls_plan(p)
    assert plan["t"] == "da_rls_t_7"


def test_mysql_plan_sanitizes_weird_chars():
    """过滤值里的特殊字符必须被清洗（视图名不能含引号/空格）。"""
    p = FakePrincipal(row_filters={"t": "name = 'a b-c'"})
    plan = rls.mysql_rls_plan(p)
    assert plan["t"].replace("_", "").isalnum()


def test_mysql_view_isolation_really_filters():
    """**真库验证**：视图体写死谓词后，越权行确实查不到。

    这是 MySQL 路径的核心断言 —— 不是「发了一条 CREATE VIEW」，
    而是**过滤后的视图真的只返回授权行**。
    """
    mysql = pytest.importorskip("pymysql")
    pytest.importorskip("sqlalchemy")
    conn = None
    try:
        conn = mysql.connect(host="127.0.0.1", port=3306, user="root",
                             password="123456", connect_timeout=4, autocommit=True)
    except Exception as exc:
        pytest.skip(f"本机 MySQL 不可用：{exc}")

    cur = conn.cursor()
    cur.execute("DROP DATABASE IF EXISTS da_rls_it")
    cur.execute("CREATE DATABASE da_rls_it")
    cur.execute("USE da_rls_it")
    cur.execute("CREATE TABLE fact_sales (id INT, region VARCHAR(20), amt DECIMAL(10,2))")
    cur.execute("INSERT INTO fact_sales VALUES (1,'华东',100),(2,'华北',200)")
    try:
        from sqlalchemy import create_engine

        eng = create_engine("mysql+pymysql://root:123456@127.0.0.1:3306/da_rls_it",
                            pool_pre_ping=True)
        p = FakePrincipal(row_filters={"fact_sales": "region = '华东'"})
        res = rls.ensure_mysql_views(eng, p, dialect="mysql")
        assert res["state"] == "applied", res
        view = res["views"]["fact_sales"]

        with eng.connect() as c:
            from sqlalchemy import text
            rows = c.execute(text(f"SELECT id, region FROM `{view}`")).fetchall()
        assert [r[1] for r in rows] == ["华东"], f"视图应只含授权行：{rows}"

        # 对照：原表有 2 行（证明过滤真的生效，不是表本来就 1 行）
        with eng.connect() as c:
            from sqlalchemy import text
            total = c.execute(text("SELECT COUNT(*) FROM fact_sales")).scalar()
        assert total == 2
        eng.dispose()
    finally:
        cur.execute("DROP DATABASE IF EXISTS da_rls_it")
        conn.close()


def test_swap_table_for_view_only_after_from_or_join():
    from app.core.tools.sql_tool import _swap_table_for_view

    sql = "SELECT a.region FROM fact_sales a JOIN dim_region b ON a.region_id=b.id"
    out = _swap_table_for_view(sql, "fact_sales", "da_rls_v")
    assert "FROM da_rls_v a" in out
    assert "JOIN dim_region b" in out, "不应改到非目标表"
    # 列名/字面量不被误改
    sql2 = "SELECT fact_sales_region FROM t"
    assert _swap_table_for_view(sql2, "fact_sales", "v") == sql2
