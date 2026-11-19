# 任务：SQL 校验升级为 AST 校验层（P0-2）

你是 Codex / Claude Code 子 agent，在 **Enterprise Data Analyst Agent** 项目里独立完成这一条线。

## 0. 环境与铁律

- 项目根：`D:/work/项目/Enterprise Data Analyst Agent`（Windows，git-bash）
- 当前分支：**`opt/sql-ast-guard`**（已切好，直接在上面改）
- 用 **venv 的 python**：`venv/Scripts/python.exe`（`.venv` 里没有 pytest）
- 必须清代理：所有终端命令前加 `env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY`
- native 程序（python/node/git）传路径用 `C:/Users/x` 正斜杠形式，不要 `/c/Users/x`
- **只改这条线该改的文件**，不要碰 `app/eval/`（另一条线在做）

## 1. 背景（已调研，别重复调研）

企业 Text-to-SQL 的六类结构性失败之一：**静默语义错误**——SQL 语法正确、能跑、返回数字，但**语义不是用户要的**；以及**越权/误查**——查了不该查的表列。
业界共识（GitHub 官方 Qubot 复盘 + 多份生产 playbook）：
- **不要靠字符串匹配判 SQL 是否安全**（注释夹心、大小写、嵌套都能绕过）
- **执行前用 SQL AST 校验**：语句类型只允许 SELECT / 表名白名单 / 列名白名单 / 必含用户或租户过滤条件 / 必须有 LIMIT / 只允许预定义 join
- 校验不过 → **把真实表/列清单回灌进 error**，让上层 REPLAN 拿得到上下文

项目现状（先自己读代码确认，别信我说的）：
- `app/core/tools/sql_tool.py`（258 行）：现有**正则**拦 DML/DDL + 强制 LIMIT + `data_guard` 表/列/行过滤
- `app/core/agents/data_analyst/sql_precheck.py`（324 行）：方言预检（DATE_TRUNC/DATE_FORMAT/INTERVAL/::/反引号），**纯函数**，纪律是「宁漏不误」——只判带限定符的 `alias.column`
- `app/core/security/data_guard.py`（217 行）：表/列/行三级权限
- 数据源方言：sqlite / postgresql / mysql（见 `config.py` 的 `data_db_dialect`）

## 2. 目标

在**不破坏现有正则层**的前提下，新增一层 **AST 校验**，覆盖正则拦不住的东西：

1. **语句类型**：只允许 `SELECT`（WITH ... SELECT 允许）。AST 判定，不看正则。
2. **表名白名单**：SQL 里出现的表 ⊆ `data_guard` 允许表集合（含子查询、CTE、join 的所有表）。
3. **列名白名单**：引用的列 ⊆ 允许列集合。
4. **必需过滤条件**：若 `data_guard` 声明了行级过滤（如 `user_id`），SQL 的 WHERE 必须体现（至少要出现在 AST 的某处，作为列引用）——**这条如果实现成本高可降级为「有则校验、无则跳过」，但必须在代码注释和报告里如实说明**。
5. **LIMIT**：必须有顶层 LIMIT（现有正则层已有，AST 层复核）。
6. **预定义 join**：join 的两表必须在 `data_guard` 声明的允许 join 对里；未声明的 join 对 → 拦。

## 3. 技术选型

- 优先 **`sqlglot`**（纯 Python、支持 sqlite/postgres/mysql 多方言、AST 遍历成熟）。
- 先确认它是否已在依赖里；不在就**加进 `pyproject.toml` 的 `[project.dependencies]` 并同步 `requirements.txt`**（项目有明文纪律：权威源是 pyproject，requirements 是冗余副本，必须同步，否则记为依赖漂移）。
- 方言映射用现有 `sql_precheck.normalize_engine()`。
- **失败要 fail-soft**：`sqlglot` 解析不了（方言差异、新语法）时**不得打挂主链路**——退回现有正则层 + 记 warning。项目里大量模块都是这个纪律，照做。

## 4. 交付物

1. `app/core/agents/data_analyst/sql_ast_guard.py`（新文件）
   - 纯函数、不碰 state/DB、不抛异常（与 `sql_precheck.py` 同风格，注释里写清「为什么」）
   - 返回结构化结果：`(ok: bool, violations: list[dict], detail: str)`，violation 带稳定 code（如 `AST-SQL-001`）
2. `sql_tool.py` 接入：在现有正则校验**之后**、执行**之前**调用 AST 层；不通过 → 走现有失败路径，error 里带**真实表/列清单 + 方言要点**（复用 `sql_precheck` 已有的文案）
3. 测试：`tests/test_sql_ast_guard.py`（新），**必须包含对抗用例**：
   - 注释夹心绕过（`SEL/**/ECT`、`SELECT` 拆断）
   - 大小写/换行混淆
   - 子查询/CTE 里藏非白名单表
   - join 未预定义的表对
   - 缺 LIMIT
   - **正确 SQL 不被误杀**（回归保护，这条最重要）
4. **回归**：`venv/Scripts/python.exe -m pytest tests/test_sql_precheck.py tests/test_sql_tool*.py tests/test_e2_free_sql.py -q` 必须全绿（先确认这些文件名实际存在，可能叫别的名，用 `ls tests | grep -i sql` 找）

## 5. 验收（必须真跑，把输出贴出来）

- [ ] 新测试文件全绿（贴 `pytest -q` 结果尾部）
- [ ] SQL 相关既有测试全绿（贴结果）
- [ ] 对抗用例确实能拦住（贴一个最小复现：构造的 SQL + 返回的 violation code）
- [ ] 正确 SQL 不误杀（贴一条真实业务 SQL 的放行结果）
- [ ] `git diff --stat` 贴出来

## 6. 报告要求（最终回复）

**诚实优先**：做不到的写「做不到 + 原因」，不要包装成完成。
结构：
1. 改了什么（文件 + 行数）
2. 真跑证据（命令 + 输出尾部）
3. 对抗用例拦截清单（构造 → 结果）
4. 误杀检查结果
5. 未完成/有争议的点
6. 对 `docs/progress/OPTIMIZATION-2026-11.md` 里 P0-2 的落地建议（要具体到函数名）

## 7. 不要做

- 不要改 `app/eval/`、`web/`、`deploy/`
- 不要动 `sql_precheck.py` 的现有行为（只能调用它）
- 不要引入需要编译的 C 扩展依赖
- 不要写「应该」「建议」为主的空话——**要真代码 + 真测试 + 真输出**
