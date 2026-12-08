"""预制（seed）MCP server 与 Skills 到本 agent 的存储层。

幂等：已存在的 server id / 技能 id 跳过，不重复写。可直接重跑。
走项目自己的 store 层（MCPServerStore / SkillStore），不手搓 JSON。

- MCP：只预制**已用本项目 probe 真实握手成功**的 server。
  sqlite-explorer 默认启用（只读 SQLite，正对 sample_enterprise.db）；
  everything 仅作连通性参考，默认停用（含非只读工具）。
  mcp-plots 与 mcp 2.x 不兼容，**不预制**。
- Skills：从 vendor 的 travisjneuman/.claude 复制 4 个数据分析相关技能，
  保留原 SKILL.md（含其 frontmatter），只旁挂本机 .meta.json。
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
SKILLS_SRC = VENDOR / "travis-skills"
SKILLS_SRC_URL = "https://github.com/travisjneuman/.claude.git"

MCP_SERVERS = [
    {
        "id": "sqlite-explorer-uvx",
        "name": "SQLite Explorer (只读)",
        "transport": "stdio",
        "command": "uvx",
        "args": ["--from", "fastmcp==0.4.1", "fastmcp", "run",
                 str(ROOT / "data" / "vendor" / "sqlite-explorer" / "sqlite_explorer.py")],
        "env": {"SQLITE_DB_PATH": str(ROOT / "data" / "sample_enterprise.db")},
        "read_only": True,
        "enabled": True,
        "description": "只读 SQLite 探索（read_query/list_tables/describe_table）。"
                       "锁定 fastmcp==0.4.1（新版移除了 log_level 参数会启动失败）。"
                       "首次运行 uvx 需联网拉包，之后走缓存。",
    },
    {
        "id": "mcp-everything-ref",
        "name": "MCP Everything (参考·默认停用)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-everything"],
        "env": {},
        "read_only": False,
        "enabled": False,
        "description": "官方 everything server，16 个工具，仅作 stdio 连通性/握手参考。"
                       "含 echo/gzip 等非只读工具，故默认停用、不进 Agent 工具表。",
    },
]

# (源目录名, 本地技能 id)。均为 travisjneuman/.claude 里的数据分析相关技能。
SKILLS = [
    ("statistics-verifier", "statistics-verifier"),
    ("data-science", "data-science"),
    ("database-expert", "database-expert"),
    ("data-engineering", "data-engineering"),
]

TEST_RESIDUE_PATTERNS = (r"^(skill-[0-9a-f]{8})(-\d+)?$", r"^\d+(-\d+)?$")


def vendor_sources() -> bool:
    """clone vendor 依赖（浅克隆），已存在则跳过。返回是否成功。"""
    VENDOR.mkdir(parents=True, exist_ok=True)
    targets = {
        SKILLS_SRC: SKILLS_SRC_URL,
        VENDOR / "sqlite-explorer":
            "https://github.com/hannesrudolph/sqlite-explorer-fastmcp-mcp-server.git",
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
        print(f"[mcp] 预制 {item['id']} (enabled={item['enabled']}, read_only={item['read_only']})")


def import_skill(src_md: Path, skill_id: str) -> bool:
    """按 SkillStore 的目录约定落一个技能：保留原 SKILL.md + 旁挂 .meta.json。"""
    from app.core.skills.store import META_FILENAME, SkillStore, get_skill_store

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
    # 源目录里的 references/ 等附属文件一并带上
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
        "enabled": True, "origin": "import:travisjneuman/.claude",
        "created_at": now, "updated_at": now,
    })
    print(f"[skill] 导入 {skill_id}")
    return True


def seed_skills() -> bool:
    ok = True
    for src_name, sid in SKILLS:
        src_md = SKILLS_SRC / "skills" / src_name / "SKILL.md"
        if not import_skill(src_md, sid):
            ok = False
    return ok


def clean_test_residue() -> int:
    """删掉 data/skills 里的测试残留（96 字节占位垃圾），避免污染 catalog。"""
    import re
    from app.core.skills.store import get_skill_store

    store: SkillStore = get_skill_store()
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
    seed_mcp()
    if SKILLS_SRC.is_dir():
        seed_skills()
    else:
        print("[skill] vendor 未就绪，跳过技能导入")
    clean_test_residue()

    from app.core.integrations.mcp_client.store import get_mcp_server_store
    from app.core.skills.store import get_skill_store
    print("\n== 结果 ==")
    print("MCP servers:", json.dumps(
        [{"id": s.get("id"), "enabled": s.get("enabled")} for s in get_mcp_server_store().list()],
        ensure_ascii=False))
    print("Skills total:", len(get_skill_store().list(include_body=False)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
