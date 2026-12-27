"""预制（seed）MCP server 与 Skills 到本 agent 的存储层。

幂等：已存在的 server id / 技能 id 跳过，不重复写。可直接重跑。
走项目自己的 store 层（MCPServerStore / SkillStore），不手搓 JSON。

- MCP：只预制**已用本项目 probe 真实握手成功**的 server。
  * dbhub-sqlite：DBHub 只读 SQLite（默认指向 data/sample_enterprise.db，2 个工具）
  * duckdb-motherduck：MotherDuck DuckDB 只读（默认指向 data/sample_analytics.duckdb，4 个工具）
  * excel-mcp-readonly：Excel MCP 只读（仅允许 data/ 下工作簿，8 个工具）
  * fetch：官方只读网页抓取（默认停用；会访问外网/内网 URL）
  * chart-antv：AntV 图表生成（默认停用；默认调用公网渲染服务）
- Skills：从 GitHub 官方/社区仓库复制完整技能目录（保留 SKILL.md 与附属文件），
  只旁挂本机 .meta.json：
  * anthropics/skills（Apache-2.0）：xlsx / pdf / docx / pptx
  * travisjneuman/.claude（MIT）：data-science / database-expert /
    data-engineering / statistics-verifier
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

VENDOR = ROOT / "data" / "vendor"
ANTHROPIC_SKILLS_SRC = VENDOR / "anthropics-skills"
TRAVIS_SKILLS_SRC = VENDOR / "travis-skills"
ANTHROPIC_SKILLS_URL = "https://github.com/anthropics/skills.git"
TRAVIS_SKILLS_URL = "https://github.com/travisjneuman/.claude.git"

MCP_SERVERS = [
    {
        "id": "dbhub-sqlite",
        "name": "DBHub SQLite (只读)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@bytebase/dbhub@2.7.2", "--transport", "stdio",
                 "--config", "config/mcp/dbhub.toml"],
        "env": {},
        "read_only": True,
        "enabled": True,
        "description": "DBHub 只读 SQLite（execute_sql/search_objects），默认指向 "
                       "data/sample_enterprise.db；改 config/mcp/dbhub.toml 的 DSN 可切 "
                       "MySQL/PostgreSQL/DuckDB 等。",
    },
    {
        "id": "duckdb-motherduck",
        "name": "DuckDB (只读)",
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-motherduck==1.1.1", "--db-path",
                 "data/sample_analytics.duckdb"],
        "env": {},
        "read_only": True,
        "enabled": True,
        "description": "MotherDuck DuckDB MCP 只读模式（execute_query/list_databases/"
                       "list_tables/list_columns），默认指向 data/sample_analytics.duckdb。",
    },
    {
        "id": "excel-mcp-readonly",
        "name": "Excel MCP (只读)",
        "transport": "stdio",
        "command": "uvx",
        "args": ["excel-mcp-server==2.6.1", "stdio", "--read-only",
                 "--allow-dir", "data"],
        "env": {},
        "read_only": True,
        "enabled": True,
        "description": "Excel MCP 只读模式（describe_workbook/read_range/find_cells 等 "
                       "8 个工具），仅允许读取 data/ 下工作簿。",
    },
    {
        "id": "fetch",
        "name": "Fetch (官方·默认停用)",
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-fetch==2026.12.25"],
        "env": {},
        "read_only": True,
        "enabled": False,
        "description": "官方只读网页抓取（fetch）。会访问外网/内网 URL，默认停用；"
                       "确认网络边界后再启用。",
    },
    {
        "id": "chart-antv",
        "name": "AntV Chart (默认停用)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@antv/mcp-server-chart@0.9.10"],
        "env": {},
        "read_only": True,
        "enabled": False,
        "description": "AntV 27 种图表生成工具。默认调用 AntV 公网渲染服务；"
                       "有数据出境风险，默认停用。自建 VIS_REQUEST_SERVER 后再启用。",
    },
]

# (源 SKILL.md 路径, 本地技能 id, 来源标识)
SKILLS = [
    (ANTHROPIC_SKILLS_SRC / "skills" / "xlsx" / "SKILL.md",
     "xlsx", "import:anthropics/skills"),
    (ANTHROPIC_SKILLS_SRC / "skills" / "pdf" / "SKILL.md",
     "pdf", "import:anthropics/skills"),
    (ANTHROPIC_SKILLS_SRC / "skills" / "docx" / "SKILL.md",
     "docx", "import:anthropics/skills"),
    (ANTHROPIC_SKILLS_SRC / "skills" / "pptx" / "SKILL.md",
     "pptx", "import:anthropics/skills"),
    (TRAVIS_SKILLS_SRC / "skills" / "data-science" / "SKILL.md",
     "data-science", "import:travisjneuman/.claude"),
    (TRAVIS_SKILLS_SRC / "skills" / "database-expert" / "SKILL.md",
     "database-expert", "import:travisjneuman/.claude"),
    (TRAVIS_SKILLS_SRC / "skills" / "data-engineering" / "SKILL.md",
     "data-engineering", "import:travisjneuman/.claude"),
    (TRAVIS_SKILLS_SRC / "skills" / "statistics-verifier" / "SKILL.md",
     "statistics-verifier", "import:travisjneuman/.claude"),
]

TEST_RESIDUE_PATTERNS = (r"^(skill-[0-9a-f]{8})(-\d+)?$", r"^\d+(-\d+)?$")


def vendor_sources() -> bool:
    """clone vendor 依赖（浅克隆），已存在则跳过。返回是否成功。"""
    VENDOR.mkdir(parents=True, exist_ok=True)
    targets = {
        ANTHROPIC_SKILLS_SRC: ANTHROPIC_SKILLS_URL,
        TRAVIS_SKILLS_SRC: TRAVIS_SKILLS_URL,
    }
    ok = True
    for dest, url in targets.items():
        if (dest / ".git").is_dir():
            print(f"[vendor] 已存在，跳过 {dest.name}")
            continue
        print(f"[vendor] clone {url} -> {dest}")
        r = subprocess.run(["git", "clone", "--depth", "1", url, str(dest)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(f"[vendor] FAILED {dest.name}: {r.stderr.strip()[:200]}")
            ok = False
    return ok


def ensure_sample_files() -> None:
    """生成 MCP 预置所需的本地样例文件（已存在则跳过）。"""
    data_dir = ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    duckdb_path = data_dir / "sample_analytics.duckdb"
    if not duckdb_path.exists():
        # mcp-server-motherduck 1.1.1 固定 duckdb==1.5.6；本机 venv 可能是
        # duckdb 2.x（storage v69），写出的文件 1.5.6 读不了。用 uvx 里同版本
        # 的 duckdb 生成样例库，保证预置 server 能直接打开。
        code = (
            "import sys, duckdb\n"
            "p = sys.argv[1]\n"
            "con = duckdb.connect(p)\n"
            "con.execute('CREATE TABLE sales(region VARCHAR, revenue DOUBLE, orders INTEGER)')\n"
            "con.executemany('INSERT INTO sales VALUES (?, ?, ?)', "
            "[('华东', 120.5, 12), ('华北', 80.0, 8), ('华南', 95.2, 10)])\n"
            "con.close()\n"
        )
        r = subprocess.run(
            ["uvx", "--from", "mcp-server-motherduck==1.1.1",
             "python", "-c", code, str(duckdb_path)],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            print(f"[sample] DuckDB 样例生成失败：{r.stderr.strip()[:300]}")
        else:
            print(f"[sample] 生成 {duckdb_path.relative_to(ROOT)}")

    xlsx_path = data_dir / "sample_sales.xlsx"
    if not xlsx_path.exists():
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "sales"
        ws.append(["region", "revenue", "orders"])
        ws.append(["华东", 120.5, 12])
        ws.append(["华北", 80.0, 8])
        ws.append(["华南", 95.2, 10])
        wb.save(xlsx_path)
        print(f"[sample] 生成 {xlsx_path.relative_to(ROOT)}")


def seed_mcp() -> None:
    from app.core.integrations.mcp_client.store import get_mcp_server_store

    store = get_mcp_server_store()
    existing = {s.get("id") for s in store.list()}
    for spec in MCP_SERVERS:
        sid = spec["id"]
        if sid in existing:
            print(f"[mcp] 已存在，跳过 {sid}")
            continue
        item = store.create(dict(spec))
        print(f"[mcp] 预制 {item['id']} (enabled={item['enabled']}, "
              f"read_only={item['read_only']})")


def import_skill(src_md: Path, skill_id: str, origin: str) -> bool:
    """按 SkillStore 的目录约定落一个技能：保留原 SKILL.md + 旁挂 .meta.json。"""
    from app.core.skills.store import SkillStore, get_skill_store

    store: SkillStore = get_skill_store()
    dest = store._skill_dir(skill_id)
    if (dest / "SKILL.md").is_file():
        print(f"[skill] 已存在，跳过 {skill_id}")
        return True
    if not src_md.is_file():
        print(f"[skill] 源缺失 {skill_id}: {src_md}")
        return False
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_md, dest / "SKILL.md")
    src_dir = src_md.parent
    for child in src_dir.iterdir():
        if child.name == "SKILL.md":
            continue
        target = dest / child.name
        if child.is_dir():
            shutil.copytree(child, target, dirs_exist_ok=True)
        else:
            shutil.copy2(child, target)
    now = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    store._write_meta(skill_id, {
        "enabled": True, "origin": origin,
        "created_at": now, "updated_at": now,
    })
    print(f"[skill] 导入 {skill_id} ({origin})")
    return True


def seed_skills() -> bool:
    ok = True
    for src_md, sid, origin in SKILLS:
        if not import_skill(src_md, sid, origin):
            ok = False
    return ok


def clean_test_residue() -> int:
    """删掉 data/skills 里的测试残留（96 字节占位垃圾），避免污染 catalog。"""
    import re
    from app.core.skills.store import get_skill_store

    store = get_skill_store()
    root = store.root
    if not root.is_dir():
        return 0
    pats = [re.compile(p) for p in TEST_RESIDUE_PATTERNS]
    removed = 0
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if any(p.match(child.name) for p in pats):
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
    print(f"[clean] 删除测试残留技能目录 {removed} 个")
    return removed


def main() -> int:
    print("== 预制 MCP + Skills ==")
    if not vendor_sources():
        print("vendor clone 失败，技能/部分 server 可能无法预制。")
    ensure_sample_files()
    seed_mcp()
    if ANTHROPIC_SKILLS_SRC.is_dir() and TRAVIS_SKILLS_SRC.is_dir():
        seed_skills()
    else:
        print("[skill] vendor 未就绪，跳过技能导入")
    clean_test_residue()

    from app.core.integrations.mcp_client.store import get_mcp_server_store
    from app.core.skills.store import get_skill_store
    print("\n== 结果 ==")
    print("MCP servers:", json.dumps(
        [{"id": s.get("id"), "enabled": s.get("enabled")}
         for s in get_mcp_server_store().list()],
        ensure_ascii=False))
    print("Skills total:", len(get_skill_store().list(include_body=False)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
