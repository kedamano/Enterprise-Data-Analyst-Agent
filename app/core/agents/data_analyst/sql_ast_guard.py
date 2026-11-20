r"""E2-03b：SQL AST 校验层（P0-2）——执行前用 sqlglot 做六项确定性校验。

为什么在正则层之外再叠一层 AST：
- 既有 sql_tool.guard_readonly_sql 是字符串正则：注释夹心（SEL/**/ECT）、
  大小写换行混合、子查询/CTE 里的表名、LIMIT 出现在子查询里……都能绕过正则。
  正则拦不住的东西靠 AST 判定；正则先拦的，本层不会放行（两层叠加）。
- 本模块用 sqlglot 把 SQL 解析成 AST，判定（按数据可得性启用）：
    1. 语句类型仅 SELECT（WITH ... SELECT / UNION 允许；其余 → AST-SQL-001）
    2. 表名 ∈ schema 白名单（含子查询/CTE/join 的**所有**表；CTE 名本身不算表；
       upload.<t> 上传表不比对主库 schema，但自动豁免其列检查）
    3. 列名 ∈ 所属表的允许列集合（能证明归属的 alias.col / table.col 才判；
       裸列名不判——与 sql_precheck.unknown_references 同一「宁漏不误杀」纪律）
    4. 行级过滤：data_guard 声明了行级过滤的表，其过滤列（如 region_id）必须
       以「该表限定的列引用」出现在 SQL 某处。有则校验、无则跳过。
    5. LIMIT：最外层 SELECT/UNION 必须有 LIMIT。sql_tool 会兜底补，但用户自己
       写的 SQL 没带时先拦下，给 REPLAN 明确语义（AST-SQL-005）。
    6. join：join 的两表必须命中 data_guard 的预定义 join 白名单；未声明白名单
       则不拦 join（保持现状，不误杀既有 free-form join）。

fail-soft 纪律（与 sql_precheck.py 同款）：
- sqlglot 解析失败（方言差异/新语法/极端输入）→ 不抛、不拦，返回 (True, [], "parse-failed")，
  由外层正则 + 数据库本身兜底；绝不因解析器不认识把一条正确 SQL 打死。
- 无 schema / sqlglot 不可用（导入失败）→ 只验语句类型 + LIMIT，其余无法判定就放行。
- 本模块纯函数：不碰 state / DB / 网络。
- 方言经 sql_precheck.normalize_engine() 归一化，sqlglot 按 sqlite/postgres/mysql 解析。

返回结构：(ok: bool, violations: list[dict], detail: str)
- violation 使用稳定 code：AST-SQL-001（语句类型）/002（表）/003（列）/004（行过滤）/
  005（LIMIT）/006（join）/007（注释拆分关键字）。
"""
from __future__ import annotations

import re
from typing import Any

from .sql_precheck import normalize_engine

# sqlglot 延迟导入：即使 sqlglot 缺失，本模块也能被 import（fail-soft 最后一层）
try:
    from sqlglot import parse_one
    from sqlglot import exp as _gexp
except Exception:  # pragma: no cover - sqlglot 缺失时整体 fail-open
    parse_one = None
    _gexp = None

_ALLOWED_DIALECTS = {"sqlite", "postgres", "mysql"}

# 方言要点（写进 AST error 给 REPLAN；与 sql_precheck 的提示同源措辞）
_ENGINE_NOTES = {
    "sqlite": (
        "SQLite 方言：日期用 strftime()/date()，不要 DATE_TRUNC/DATE_FORMAT/INTERVAL；"
        "标识符用双引号，`x::type` 改 CAST(x AS type)"
    ),
    "postgres": "PostgreSQL 方言：DATE_TRUNC/DATE_FORMAT/INTERVAL 是原生写法，可直接使用",
    "mysql": "MySQL 方言：DATE_FORMAT/INTERVAL 是原生写法；反引号标识符可用",
}

# --------------------------------------------------------------------------- #
# 注释拆分关键字检测（对抗形态：SEL/**/ECT）
# --------------------------------------------------------------------------- #
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_KEYWORD_SPLIT_RE = re.compile(r"([A-Za-z]+)/\*.*?\*/([A-Za-z]+)", re.S | re.I)
# 被注释拆开后 = 绕过只读守卫/语句类型检查的「危险关键字」（与 sql_tool 黑名单同源）。
# `SELECT/**/f`（关键字**后**接注释再接标识符）是 SQLite 合法写法 → 拼出的词
# 是 `selectf` 不在集合里，不拦；`SEL/**/ECT` 拼出 `select` → 拦。用精确词典而非一概而拦。
_DANGER_KEYWORDS = {
    "select", "delete", "drop", "insert", "update", "truncate", "alter",
    "create", "grant", "revoke", "merge", "replace", "attach", "pragma",
    "execute", "call", "handler", "union", "from", "where", "limit",
    "into", "outfile", "dumpfile", "load", "data", "load_file", "sleep",
    "benchmark", "lock", "unlock", "tables", "set", "values", "table",
    "intooutfile", "loadfile", "loaddata", "locktables", "unlocktables",
    # 关键字被注释拆成两半后拼起来的常见组合（DROP/**/TABLE → droptable）
    "droptable", "createtable", "altertable", "truncatetable", "deletefrom",
    "insertinto", "updateset", "replaceinto", "mergeinto",
}


def _comment_split_violation(sql: str) -> str:
    """返回被注释拆开的危险关键字（如 SEL/**/ECT → 'select'），无则返回空串。"""
    for left, right in _KEYWORD_SPLIT_RE.findall(sql):
        word = (left + right).lower()
        if word in _DANGER_KEYWORDS:
            return word
    return ""


def _dialect_for(engine: str | None) -> str:
    """sqlglot 方言名：unknown → sqlite（sqlglot 不认 unknown）。"""
    eng = normalize_engine(engine)
    return eng if eng in _ALLOWED_DIALECTS else "sqlite"


def _unwrap(root: Any):
    """剥掉 WITH / 括号层，返回最外层可判 LIMIT 的语句节点（Select/Union/Subquery）。"""
    node = root
    depth = 0
    while depth < 64:
        if isinstance(node, _gexp.With) and node.args.get("expression") is not None:
            node = node.args["expression"]
        elif isinstance(node, _gexp.Paren) and node.this is not None:
            node = node.this
        else:
            break
        depth += 1
    return node


def _is_allowed_statement(root: Any) -> bool:
    node = _unwrap(root)
    if isinstance(node, _gexp.Union):
        return True
    return isinstance(node, _gexp.Select)


def _top_limit(root: Any) -> bool:
    node = _unwrap(root)
    if isinstance(node, (_gexp.Select, _gexp.Union, _gexp.Subquery)):
        return bool(node.args.get("limit"))
    return False


# 聚合函数：只返回**单行标量**的查询不算「列数据查询」
_AGG_FUNCS = {"count", "sum", "avg", "min", "max", "total", "group_concat", "string_agg"}


def _is_scalar_aggregate(root: Any) -> bool:
    """是否为「纯聚合、不返回明细列」的查询（如 SELECT COUNT(*) / COUNT(DISTINCT c)）。

    判据：select 的 projections 里**只有**聚合函数调用（可有别名），
    且没有 GROUP BY（有 GROUP BY 就是分组明细，仍要 LIMIT）。
    dataset_profile 的画像查询正是这种形态。
    """
    node = _unwrap(root)
    if not isinstance(node, _gexp.Select):
        return False
    if node.args.get("group_by"):
        return False
    projections = node.args.get("expressions") or []
    if not projections:
        return False
    for p in projections:
        # 去掉别名包装后看本体
        inner = p.unalias() if hasattr(p, "unalias") else p
        if not isinstance(inner, _gexp.AggFunc):
            return False
    return True


def _cte_names(root: Any) -> set[str]:
    """所有 WITH 定义的名字（小写）——它们是查询内名字，不是物理表。"""
    names: set[str] = set()
    for cte in root.find_all(_gexp.CTE):
        alias = getattr(cte, "alias", None)
        if alias is not None:
            names.add(str(alias).lower())
        else:
            other = cte.args.get("alias")
            if other is not None:
                names.add(str(other).lower())
    return names


def _collect_tables(root: Any, cte_names: set[str]) -> list[tuple[str, str, str]]:
    """返回 [(db, name, alias)]：所有物理表（跳过 CTE 名）。"""
    out: list[tuple[str, str, str]] = []
    for table in root.find_all(_gexp.Table):
        name = (table.name or "").strip()
        if not name:
            continue
        if name.lower() in cte_names:
            continue
        out.append((str(table.db or "").strip(), name, str(table.alias or "").strip().lower()))
    return out


def _alias_map(tables: list[tuple[str, str, str]]) -> dict[str, str]:
    """alias / 裸表名 → 物理表名（小写）。upload 表映射为 upload.<name>。"""
    out: dict[str, str] = {}
    for db, name, alias in tables:
        if alias:
            out[alias] = f"upload.{name.lower()}" if db.lower() == "upload" else name.lower()
        else:
            out.setdefault(name.lower(), name.lower())
    return out


def _collect_columns(root: Any, cte_names: set[str]) -> list[tuple[str, str]]:
    """[(qualifier, name)]：能证明归属的列引用（alias.col / table.col）。"""
    out: list[tuple[str, str]] = []
    for col in root.find_all(_gexp.Column):
        qual = (col.table or "").strip()
        name = (col.name or "").strip()
        if not qual or not name:
            continue
        if col.table.lower() in cte_names:
            continue
        out.append((qual, name))
    return out


def _collect_joins(root: Any, cte_names: set[str]) -> list[tuple[str, str]]:
    """[(src, target)]：JOIN 两侧物理表名（主表取自 JOIN 所属 Select 的 FROM）。

    sqlglot 的 Join 节点 source 为 None，主表在 Select.from 里；对每个 Join，
    找它最近的 Select 祖先的 FROM 直接子表作为主表。FROM 直接子表若不是
    Table（子查询/括号）或 join 目标不是 Table（如 CTE）→ 跳过（无法判定）。
    """
    out: list[tuple[str, str]] = []
    for join in root.find_all(_gexp.Join):
        target = join.args.get("this")
        if not isinstance(target, _gexp.Table):
            continue
        parent = join
        select = None
        while parent is not None:
            if isinstance(parent, _gexp.Select):
                select = parent
                break
            parent = parent.parent
        if select is None:
            continue
        from_expr = select.args.get("from_")
        if from_expr is None:
            continue
        main = from_expr.args.get("this")
        if not isinstance(main, _gexp.Table):
            continue
        src, tgt = main.name, target.name
        if not src or not tgt or src.lower() in cte_names or tgt.lower() in cte_names:
            continue
        out.append((src, tgt))
    return out


def check_sql(
    sql: str | None,
    schema: dict[str, list[str]] | None,
    *,
    engine: str | None = None,
    allowed_tables: set[str] | None = None,
    allow_columns: dict[str, set[str]] | None = None,
    row_filter_columns: dict[str, str] | None = None,
    allowed_joins: dict[frozenset[str], str] | None = None,
    require_limit: bool = True,
) -> tuple[bool, list[dict[str, Any]], str]:
    """AST 校验入口。返回 (ok, violations, detail)，**任何情况下不抛异常**。"""
    # ---- 边界：空 SQL / sqlglot 不可用 → fail-open ----
    if not sql or not str(sql).strip():
        return True, [], "empty"
    if parse_one is None or _gexp is None:
        return True, [], "sqlglot-unavailable"

    # 无 schema：仅语句类型 / 注释拆分可判，其余项无法判定 → 放行
    schema = schema or {}
    dia = _dialect_for(engine)
    raw_sql = str(sql)

    # ---- 0. 注释拆分关键字（对抗形态：SEL/**/ECT）----
    split_word = _comment_split_violation(raw_sql)
    if split_word:
        return False, [{
            "code": "AST-SQL-007",
            "message": f"检测到注释拆分关键字 `{split_word}`"
                       "（如 SEL/**/ECT）——禁止用注释绕过关键字检测",
        }], "comment-split-keyword"

    try:
        root = parse_one(raw_sql, read=dia)
    except Exception as exc:
        # 真解析失败（方言差异/新语法/极端输入）→ fail-soft，交由正则层与执行器兜底
        return True, [], f"parse-failed:{type(exc).__name__}"

    violations: list[dict[str, Any]] = []
    cte_names = _cte_names(root)

    # ---- 1. 语句类型 ----
    if not _is_allowed_statement(root):
        violations.append({
            "code": "AST-SQL-001",
            "message": "仅允许 SELECT 查询（含 WITH ... SELECT / UNION）；禁止 DML/DDL/其他语句",
        })
        return False, violations, "non-select-statement"

    # ---- 2. 表名白名单（子查询/CTE/join 全部覆盖） ----
    known = {str(t).strip().lower(): str(t).strip() for t in schema if str(t).strip()}
    if allowed_tables:
        known.update({str(t).strip().lower(): str(t).strip() for t in allowed_tables})
    has_table_whitelist = bool(known)
    tables = _collect_tables(root, cte_names)
    alias_map = _alias_map(tables)
    unknown_tables: list[str] = []
    for db, name, alias in tables:
        if db.lower() == "upload":
            continue  # 上传表不比对主库 schema（走 data_guard 自己的规则）
        key = name.lower()
        # 表白名单为空（无 schema 也无允许表）→ 无法判定，放行（fail-soft）
        if has_table_whitelist and key not in known and key not in unknown_tables:
            unknown_tables.append(name)
    if unknown_tables:
        violations.append({
            "code": "AST-SQL-002",
            "message": "表不在白名单",
            "tables": unknown_tables,
            "allowed_tables": sorted(known),
        })
        return False, violations, "unknown-tables"

    # ---- 3. 列名白名单 ----
    has_column_data = bool(allow_columns) or bool(schema)
    if has_column_data:
        if allow_columns:
            allowed_cols = {str(k).strip().lower(): {str(c).lower() for c in v}
                            for k, v in allow_columns.items()}
        else:
            allowed_cols = {
                str(t).strip().lower(): {str(c).lower() for c in cols}
                for t, cols in schema.items()
            }
        # 上传表（含其别名）：不要求列白名单（schema 里没有它的列）
        for db, name, alias in tables:
            if db.lower() == "upload":
                allowed_cols.setdefault(name.lower(), set())
                allowed_cols.setdefault(f"upload.{name.lower()}", set())
                if alias:
                    allowed_cols.setdefault(alias, set())

        unknown_cols: list[str] = []
        unknown_col_owners: dict[str, list[str]] = {}
        for qual, name in _collect_columns(root, cte_names):
            real = alias_map.get(qual.lower(), qual.lower())
            if name.lower() in allowed_cols.get(real, set()):
                continue
            if name not in unknown_cols:
                unknown_cols.append(name)
            unknown_col_owners.setdefault(qual, [])
            if name not in unknown_col_owners[qual]:
                unknown_col_owners[qual].append(name)
        if unknown_cols:
            owner_detail = {}
            for q in unknown_col_owners:
                real = alias_map.get(q.lower(), q.lower())
                owner_detail[q] = list(schema.get(real, [])) if real in schema else []
            violations.append({
                "code": "AST-SQL-003",
                "message": "列不在所属表的白名单",
                "columns": list(dict.fromkeys(unknown_cols)),
                "column_owners": owner_detail,
            })
            return False, violations, "unknown-columns"

    # ---- 4. 行级过滤（有则校验、无则跳过） ----
    if row_filter_columns:
        required = {
            str(t).strip().lower(): str(c).strip().lower()
            for t, c in (row_filter_columns or {}).items()
            if t and str(c).strip()
        }
        if required:
            referenced: set[tuple[str, str]] = set()
            for col in root.find_all(_gexp.Column):
                tkey = str(col.table or "").strip().lower()
                cname = str(col.name or "").strip().lower()
                if tkey and cname:
                    referenced.add((tkey, cname))
            # 用别名映射归一：alias.col 也认（如 f.region_id 满足 fact_sales.region_id）
            normalized: set[tuple[str, str]] = set()
            for q, c in referenced:
                normalized.add((alias_map.get(q, q), c))
            missing: list[str] = []
            for tkey, cname in required.items():
                tkey_real = alias_map.get(tkey, tkey)
                if (tkey_real, cname) in normalized:
                    continue
                missing.append(f"{tkey}.{cname}")
            if missing:
                violations.append({
                    "code": "AST-SQL-004",
                    "message": "行级过滤：SQL 必须引用声明的过滤列",
                    "missing": sorted(missing),
                    "required": sorted(f"{t}.{c}" for t, c in required.items()),
                })
                return False, violations, "missing-row-filter-column"

    # ---- 5. LIMIT（用户自己写的 SQL 必须带最外层 LIMIT） ----
    # 只对「会返回列数据给下游」的查询强制。`SELECT COUNT(*)` /
    # `SELECT COUNT(DISTINCT col)` 这类**聚合探测**返回单行标量，加 LIMIT 无意义，
    # 而 dataset_profile 的内部画像查询正是这种形态 —— 此前一律强制 LIMIT
    # 会把只读的画像查询判失败（实测 frozen 回放里 tool_fail 由 0 变 1）。
    if require_limit and has_column_data and not _top_limit(root) and not _is_scalar_aggregate(root):
        violations.append({
            "code": "AST-SQL-005",
            "message": "缺少最外层 LIMIT（查询结果必须设上限）",
        })
        return False, violations, "missing-limit"

    # ---- 6. join 白名单 ----
    if allowed_joins:
        allowed_pairs = {frozenset(str(t).strip().lower() for t in pair)
                         for pair in allowed_joins}
        bad_joins: list[str] = []
        for src, tgt in _collect_joins(root, cte_names):
            pair = frozenset({src.lower(), tgt.lower()})
            if pair in allowed_pairs:
                continue
            desc = f"{src} JOIN {tgt}"
            if desc not in bad_joins:
                bad_joins.append(desc)
        if bad_joins:
            violations.append({
                "code": "AST-SQL-006",
                "message": "join 不在预定义白名单",
                "joins": bad_joins,
                "allowed_joins": sorted(" ↔ ".join(sorted(p)) for p in allowed_pairs) or [],
            })
            return False, violations, "unlisted-join"

    return True, [], f"ok-{dia}"


def engine_label(engine: str | None) -> str:
    """人类可读方言名（写进 error 给 REPLAN）。"""
    return normalize_engine(engine) or "sqlite"


def engine_note(engine: str | None) -> str:
    """AST 校验失败时附带的方言要点（未知引擎 → 空串）。"""
    return _ENGINE_NOTES.get(normalize_engine(engine), "")


def format_ast_error(
    sql: str | None,
    schema: dict[str, list[str]] | None,
    violations: list[dict[str, Any]],
    *,
    engine: str | None = None,
) -> str:
    """把 violations 拼成一段「模型能照做」的 error（复用 sql_precheck 的方言要点风格）。"""
    lines: list[str] = ["SQL AST 校验未通过（未执行）"]
    for v in violations or []:
        code = str(v.get("code") or "")
        msg = str(v.get("message") or "")
        line = f"[{code}] {msg}"
        if v.get("tables"):
            line += f"。违规表：{', '.join(v['tables'])}；白名单：{', '.join(v['allowed_tables']) or '（无）'}"
        if v.get("columns"):
            owners = v.get("column_owners") or {}
            detail = "; ".join(
                f"{q} 的真实列：{', '.join(c) if c else '（未提供列清单）'}"
                for q, c in owners.items()
            )
            line += f"。违规列：{', '.join(v['columns'])}；{detail}"
        if v.get("missing"):
            line += f"。缺失过滤列引用：{', '.join(v['missing'])}；声明：{', '.join(v['required'])}"
        if v.get("joins"):
            line += f"。违规 join：{', '.join(v['joins'])}；允许：{', '.join(v['allowed_joins']) or '（未声明）'}"
        lines.append(line)
    note = engine_note(engine)
    if note:
        lines.append(note)
    return "\n".join(lines)