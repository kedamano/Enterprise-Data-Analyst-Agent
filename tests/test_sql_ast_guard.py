"""P0-2：SQL AST 校验层 —— 对抗用例 + 正确 SQL 回归保护。

任务书要求锁死的对抗形态：
- 注释夹心绕过（SEL/**/ECT，正则折叠后匹配不到黑名单）
- 子查询 / CTE 藏非白名单表
- 未预定义 join
- 缺 LIMIT（含 LIMIT 藏在子查询里）
- 大小写换行混合

回归保护（最重要）：正确 SQL（模板合成、真实业务 join/window、上传表、
select *、裸列名）一律不误杀；fail-soft（解析失败 / 空 schema / sqlglot 缺失）放行。
"""
from __future__ import annotations

import pytest

from app.core.agents.data_analyst.sql_ast_guard import (
    check_sql,
    engine_note,
    format_ast_error,
)


def _cols(*names):
    return list(names)


# 与 data/sample_enterprise.db 一致的真实 schema
SCHEMA = {
    "fact_sales": _cols("sale_id", "sale_date", "region_id", "product_id",
                        "channel_id", "revenue", "orders", "customers"),
    "dim_region": _cols("region_id", "region_name", "country"),
    "dim_product": _cols("product_id", "product_name", "category"),
    "dim_channel": _cols("channel_id", "channel_name"),
}
ALLOW_COLS = {t: set(cols) for t, cols in SCHEMA.items()}
ALLOWED_JOINS = {
    frozenset({"fact_sales", "dim_region"}): "region",
    frozenset({"fact_sales", "dim_product"}): "product",
}
ROW_FILTER = {"fact_sales": "region_id"}  # 行级过滤声明了 fact_sales.region_id


def _check(sql, **kw):
    return check_sql(sql, SCHEMA, engine="sqlite",
                     allow_columns=ALLOW_COLS, **kw)


# --------------------------------------------------------------------------- #
# 一、对抗用例：必须拦下
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sql,code", [
    # 注释夹心：正则层把注释折叠成 "SEL ECT" 后匹配不到任何黑名单 → 必须由 AST 拦
    ("SEL/**/ECT f.revenue FROM fact_sales f LIMIT 5", "AST-SQL-007"),
    ("SEL/**/ECT/**/ f.revenue FROM fact_sales f LIMIT 5", "AST-SQL-007"),
    ("EX/**/ECUTE something", "AST-SQL-007"),
    ("DROP/**/TABLE fact_sales", "AST-SQL-007"),

    # 子查询藏非白名单表
    ("SELECT 1 FROM (SELECT * FROM secret_table) s LIMIT 5", "AST-SQL-002"),
    ("SELECT /*x*/ 1 FROM (SELECT * FROM payroll) p LIMIT 5", "AST-SQL-002"),
    # CTE 藏非白名单表
    ("WITH c AS (SELECT * FROM secret_table) SELECT * FROM c LIMIT 5", "AST-SQL-002"),
    # 未预定义 join（dim_channel 不在白名单）；WHERE 引用过滤列避免被 004 先拦
    ("SELECT * FROM fact_sales f JOIN dim_channel c "
     "ON f.channel_id = c.channel_id WHERE f.region_id = 1 LIMIT 5", "AST-SQL-006"),
    # 缺 LIMIT（最外层没有）
    ("SELECT f.revenue FROM fact_sales f WHERE f.region_id = 1", "AST-SQL-005"),
    # LIMIT 藏在子查询里，最外层没有 → 仍拦
    ("SELECT f.revenue FROM (SELECT * FROM fact_sales f LIMIT 100) f "
     "WHERE f.region_id = 1", "AST-SQL-005"),
    # 行级过滤：声明了 region_id 但 SQL 未引用
    ("SELECT f.revenue FROM fact_sales f LIMIT 5", "AST-SQL-004"),
])
def test_adversarial_cases_are_blocked(sql, code):
    ok, violations, _detail = _check(sql, row_filter_columns=ROW_FILTER,
                                     allowed_joins=ALLOWED_JOINS)
    assert ok is False, f"对抗用例必须拦下: {sql}"
    codes = [v["code"] for v in violations]
    assert code in codes, (sql, codes)


def test_wrong_column_reports_real_column_inventory():
    """列错误必须带真实列清单（error 里能查到 fact_sales 的真实列）。"""
    ok, violations, _detail = _check(
        "SELECT f.order_id FROM fact_sales f WHERE f.region_id = 1 LIMIT 5")
    assert ok is False
    assert violations[0]["code"] == "AST-SQL-003"
    assert "order_id" in violations[0]["columns"]
    err = format_ast_error("SELECT f.order_id FROM fact_sales f", SCHEMA,
                           violations, engine="sqlite")
    assert "order_id" in err and "sale_id" in err, err


def test_non_select_statement_blocked():
    ok, violations, _detail = _check("UPDATE fact_sales SET revenue = 0")
    assert ok is False
    assert violations[0]["code"] == "AST-SQL-001"


# --------------------------------------------------------------------------- #
# 二、正确 SQL 不误杀（回归保护，最重要）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sql", [
    # 带行过滤声明：SQL 必须引用 fact_sales.region_id（001-006 之外的回归）
    ("SELECT f.region_id, SUM(f.revenue) AS rev FROM fact_sales f "
     "GROUP BY f.region_id ORDER BY rev DESC LIMIT 20"),
    ("SELECT r.region_name, f.revenue FROM fact_sales f "
     "JOIN dim_region r ON f.region_id = r.region_id "
     "WHERE f.region_id = 1 LIMIT 5"),
    ("SELECT f.revenue FROM fact_sales f WHERE f.region_id = 1 LIMIT 5"),
])
def test_correct_sql_not_blocked_with_row_filter(sql):
    ok, violations, _detail = _check(
        sql, row_filter_columns=ROW_FILTER, allowed_joins=ALLOWED_JOINS)
    assert ok is True, (sql, violations)


@pytest.mark.parametrize("sql", [
    # 模板合成 SQL（带引号裸列 + GROUP BY + LIMIT）
    ('SELECT "region_id", SUM("revenue") AS total_revenue FROM fact_sales '
     'GROUP BY "region_id" ORDER BY total_revenue DESC LIMIT 20'),
    # 真实业务：join + window（与 test_e2_free_sql 同款）
    ("SELECT r.region_name, f.channel_id, "
     "SUM(f.revenue) OVER (PARTITION BY r.region_name) AS region_total "
     "FROM fact_sales f JOIN dim_region r ON f.region_id = r.region_id "
     "LIMIT 5"),
    # 大小写换行混合（AST 大小写不敏感）
    ("SeLeCt\nf.ReVeNuE\nFROM\nfAcT_sAlEs f\nWHERE f.region_id = 1\nLiMiT 5"),
    # CTE join：CTE 名不算表，join 目标是 CTE 也不判
    ("WITH r AS (SELECT region_id, region_name FROM dim_region) "
     "SELECT f.revenue FROM fact_sales f JOIN r ON f.region_id = r.region_id "
     "LIMIT 5"),
    # select * + 裸列名：裸列不判（宁漏不误杀）
    ("SELECT * FROM fact_sales LIMIT 5"),
    ("SELECT revenue FROM fact_sales LIMIT 5"),
    # 注释只是普通分隔符（关键字后），不是拆分
    ("SELECT/*sep*/f.revenue FROM fact_sales f WHERE f.region_id = 1 LIMIT 5"),
    ("/* 普通注释 */ SELECT f.revenue FROM fact_sales f "
     "WHERE f.region_id = 1 LIMIT 5"),
    # LIMIT/**/5：注释作分隔符，合法
    ("SELECT f.revenue FROM fact_sales f WHERE f.region_id = 1 LIMIT/**/5"),
    # 上传表：不比对主库 schema，列检查豁免
    ("SELECT occupation, COUNT(*) AS n FROM upload.sleep GROUP BY occupation "
     "LIMIT 5"),
    # 递归 CTE + 顶层 LIMIT（test_sql_timeout 同款）
    ("WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt "
     "WHERE x < 1000) SELECT COUNT(*) AS n FROM cnt LIMIT 5000"),
    # UNION 顶层 LIMIT
    ("SELECT sale_id FROM fact_sales UNION ALL SELECT product_id FROM dim_product "
     "LIMIT 5"),
])
def test_correct_sql_not_blocked(sql):
    ok, violations, _detail = _check(sql)
    assert ok is True, (sql, violations)


def test_whitelisted_join_is_allowed():
    ok, violations, _detail = _check(
        "SELECT r.region_name FROM fact_sales f "
        "JOIN dim_region r ON f.region_id = r.region_id LIMIT 5",
        row_filter_columns=ROW_FILTER, allowed_joins=ALLOWED_JOINS)
    assert ok is True, violations


def test_aliased_filter_column_satisfies_row_filter():
    """行过滤列通过别名引用（f.region_id 满足 fact_sales.region_id）。"""
    ok, violations, _detail = _check(
        "SELECT f.revenue FROM fact_sales f WHERE f.region_id = 1 LIMIT 5",
        row_filter_columns=ROW_FILTER, allowed_joins=ALLOWED_JOINS)
    assert ok is True, violations


def test_aggregation_dimension_satisfies_row_filter():
    """事实表维度列出现在 GROUP BY 里也算引用（模板合成 SQL 场景）。"""
    ok, violations, _detail = _check(
        "SELECT f.region_id, SUM(f.revenue) AS rev FROM fact_sales f "
        "GROUP BY f.region_id LIMIT 20",
        row_filter_columns=ROW_FILTER)
    assert ok is True, violations


# --------------------------------------------------------------------------- #
# 三、fail-soft：解析不了/没数据 → 放行（不误杀）
# --------------------------------------------------------------------------- #
def test_parse_failure_is_fail_open():
    ok, violations, detail = _check(
        "SELECT f.revenue FROM fact_sales f WHERE f.region_id = 'O'Reilly' LIMIT 5")
    assert ok is True
    assert violations == []
    assert detail.startswith("parse-failed")


def test_no_schema_only_checks_statement_type():
    """空 schema：表/列/LIMIT 全部无法判定 → 放行（SELECT 1 探测不受扰）。"""
    ok, violations, _ = check_sql("SELECT 1", {})
    assert ok is True
    ok, violations, _ = check_sql(
        "SELECT region, amount FROM fact_sales ORDER BY amount DESC", {})
    assert ok is True


def test_sqlglot_unavailable_is_fail_open(monkeypatch):
    import app.core.agents.data_analyst.sql_ast_guard as guard
    monkeypatch.setattr(guard, "parse_one", None)
    monkeypatch.setattr(guard, "_gexp", None)
    ok, violations, detail = guard.check_sql("SELECT 1", SCHEMA)
    assert ok is True
    assert detail == "sqlglot-unavailable"


def test_empty_sql_is_fail_open():
    ok, violations, _ = check_sql("", SCHEMA)
    assert ok is True
    ok, violations, _ = check_sql(None, SCHEMA)
    assert ok is True


def test_non_select_statement_like_call_is_blocked():
    """CALL：sqlglot 解析成 Command 根 → 语句类型检查直接拦（AST-SQL-001）。"""
    ok, violations, detail = _check("CALL some_proc(1)")
    assert ok is False
    assert violations[0]["code"] == "AST-SQL-001"


# --------------------------------------------------------------------------- #
# 四、error 文案 / 方言要点
# --------------------------------------------------------------------------- #
def test_engine_note_matches_dialect():
    assert "DATE_TRUNC" in engine_note("sqlite")
    assert "DATE_FORMAT" in engine_note("mysql")
    assert "DATE_TRUNC" in engine_note("postgres")


def test_format_ast_error_contains_dialect_note():
    ok, violations, _ = _check("SELECT f.order_id FROM fact_sales f LIMIT 5")
    err = format_ast_error("SELECT f.order_id FROM fact_sales f", SCHEMA,
                           violations, engine="sqlite")
    assert "SQL AST 校验未通过" in err
    assert "[AST-SQL-003]" in err
    assert "SQLite 方言" in err

# ---------------------------------------------------------------------------
# 回归：聚合探测查询不该被 LIMIT 规则拦（dataset_profile 的内部查询形态）
# ---------------------------------------------------------------------------
def test_scalar_aggregate_is_exempt_from_limit():
    """`SELECT COUNT(*)` / `COUNT(DISTINCT c)` 返回单行标量，加 LIMIT 无意义。

    背景：dataset_profile 的画像查询就是这种形态，此前一律强制 LIMIT
    会把只读的画像查询判失败（实测 frozen 回放 tool_fail 0→1）。
    """
    sch = {"fact_sales": ["region_id", "revenue"]}
    for sql in ("SELECT COUNT(*) FROM fact_sales",
                "SELECT COUNT(DISTINCT region_id) FROM fact_sales"):
        ok, violations, detail = check_sql(
            sql, sch, engine="sqlite",
            allowed_tables=set(sch), allow_columns=sch)
        assert ok, f"聚合查询应放行：{sql} -> {violations}"
        assert detail == "ok-sqlite"


def test_grouped_detail_still_requires_limit():
    """有 GROUP BY 的分组明细仍必须带 LIMIT（聚合豁免不适用）。"""
    sch = {"fact_sales": ["region_id", "revenue"]}
    sql = "SELECT region_id, SUM(revenue) FROM fact_sales GROUP BY region_id"
    ok, violations, _ = check_sql(
        sql, sch, engine="sqlite", allowed_tables=set(sch), allow_columns=sch)
    assert not ok
    assert any(v["code"] == "AST-SQL-005" for v in violations)
