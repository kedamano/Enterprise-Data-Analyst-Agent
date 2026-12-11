"""FILETOOL/01：Claude Code 式通用文件工具（read/write/edit/grep）。

契约：
1. 四工具全部沙箱在 session_workdir 内 —— ``..`` / 绝对路径 / symlink 逃逸一律拒绝。
2. read 有界（默认 2000 行、单行 2000 字符），大文件报错提示分段而非静默截断。
3. edit 要求 old_str 唯一命中（命中 >1 且未 replace_all 拒绝），未命中拒绝。
4. grep 正则搜索 + glob 过滤 + 命中数有界。
5. 经 execute_tool 走统一护栏（REGISTRY 一致性由 test_tool_permissions 钉）。
"""
from __future__ import annotations

import os

import pytest

from app.core.tools import execute_tool
from app.core.tools import file_tool
from app.core.tools.specs import TOOL_SPECS


# --------------------------------------------------------------------------- #
# 1. 工具注册
# --------------------------------------------------------------------------- #
def test_file_tools_declared_and_bound():
    for name in ("file_read", "file_write", "file_edit", "file_grep"):
        assert name in TOOL_SPECS, name
        assert name in __import__("app.core.tools", fromlist=["REGISTRY"]).REGISTRY


# --------------------------------------------------------------------------- #
# 2. read / write 正常路径
# --------------------------------------------------------------------------- #
def test_write_then_read_roundtrip(tmp_path):
    wd = str(tmp_path)
    w = file_tool.write({"path": "notes/a.txt", "content": "第一行\n第二行\n"}, wd)
    assert w["ok"] is True, w
    r = file_tool.read({"path": "notes/a.txt"}, wd)
    assert r["ok"] is True
    assert r["total_lines"] == 2
    assert "1\t第一行" in r["content"]
    assert "2\t第二行" in r["content"]


def test_read_offset_and_limit(tmp_path):
    wd = str(tmp_path)
    file_tool.write({"path": "nums.txt",
                     "content": "\n".join(str(i) for i in range(1, 11))}, wd)
    r = file_tool.read({"path": "nums.txt", "offset": 2, "limit": 3}, wd)
    lines = r["content"].splitlines()
    assert lines[0].startswith("3\t")
    assert lines[-1].startswith("5\t")


# --------------------------------------------------------------------------- #
# 3. 沙箱越界（read/write/edit/grep 全覆盖）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("tool,params", [
    ("read", {"path": "../escape.txt"}),
    ("write", {"path": "../../evil.txt", "content": "x"}),
    ("edit", {"path": "../x.txt", "old_str": "a", "new_str": "b"}),
    ("grep", {"pattern": "x", "path": "../../"}),
])
def test_traversal_rejected(tmp_path, tool, params):
    wd = str(tmp_path)
    res = getattr(file_tool, tool)(params, wd)
    assert res["ok"] is False
    assert "沙箱" in (res["error"] or "") or "相对路径" in (res["error"] or "")


@pytest.mark.parametrize("tool,params", [
    ("read", {"path": "/etc/hostname"}),
    ("write", {"path": "/tmp/evil.txt", "content": "x"}),
    ("grep", {"pattern": "x", "path": "/"}),
])
def test_absolute_path_rejected(tmp_path, tool, params):
    res = getattr(file_tool, tool)(params, str(tmp_path))
    assert res["ok"] is False


def test_symlink_escape_rejected(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    link = sandbox / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError:  # Windows 无符号链接权限时跳过
        pytest.skip("symlink not permitted")
    res = file_tool.read({"path": "link.txt"}, str(sandbox))
    assert res["ok"] is False


# --------------------------------------------------------------------------- #
# 4. edit 唯一命中约束
# --------------------------------------------------------------------------- #
def test_edit_requires_unique_match(tmp_path):
    wd = str(tmp_path)
    file_tool.write({"path": "e.txt", "content": "aaa\nbbb\naaa"}, wd)
    dup = file_tool.edit({"path": "e.txt", "old_str": "aaa", "new_str": "z"}, wd)
    assert dup["ok"] is False
    assert "唯一" in dup["error"]
    ok = file_tool.edit({"path": "e.txt", "old_str": "bbb", "new_str": "B"}, wd)
    assert ok["ok"] is True
    assert "B" in file_tool.read({"path": "e.txt"}, wd)["content"]
    allr = file_tool.edit({"path": "e.txt", "old_str": "aaa", "new_str": "z",
                           "replace_all": True}, wd)
    assert allr["ok"] is True and allr["replacements"] == 2


def test_edit_missing_old_str(tmp_path):
    wd = str(tmp_path)
    file_tool.write({"path": "m.txt", "content": "hello"}, wd)
    res = file_tool.edit({"path": "m.txt", "old_str": "nope", "new_str": "x"}, wd)
    assert res["ok"] is False and "未命中" in res["error"]


# --------------------------------------------------------------------------- #
# 5. grep：正则 + glob + 命中上限
# --------------------------------------------------------------------------- #
def test_grep_finds_matches_with_glob(tmp_path):
    wd = str(tmp_path)
    file_tool.write({"path": "src/a.py", "content": "x = 1\nY = 2\n"}, wd)
    file_tool.write({"path": "src/b.md", "content": "x appears here\n"}, wd)
    res = file_tool.grep({"pattern": r"x", "path": "src", "glob": "*.py"}, wd)
    assert res["ok"] is True
    files = {m["file"] for m in res["matches"]}
    assert files == {"a.py"}, files
    assert res["matches"][0]["line"] == 1


def test_grep_dedup_no_truncation_flag_under_limit(tmp_path):
    wd = str(tmp_path)
    file_tool.write({"path": "d.txt", "content": "\n".join(["hit"] * 5)}, wd)
    res = file_tool.grep({"pattern": "hit", "path": "."}, wd)
    assert res["match_count"] == 5 and res["truncated"] is False


def test_grep_bad_regex(tmp_path):
    res = file_tool.grep({"pattern": "([", "path": "."}, str(tmp_path))
    assert res["ok"] is False and "正则" in res["error"]


# --------------------------------------------------------------------------- #
# 6. 经 execute_tool 的端到端（统一护栏路径）
# --------------------------------------------------------------------------- #
def test_execute_tool_end_to_end():
    sid = "ft_e2e_1"
    wd = execute_tool("s0", "file_write",
                      {"path": "e2e.txt", "content": "hello world"}, sid)
    assert wd.status == "SUCCESS", wd.error
    rd = execute_tool("s1", "file_read", {"path": "e2e.txt"}, sid)
    assert rd.status == "SUCCESS" and "hello world" in rd.output["content"]
    ed = execute_tool("s2", "file_edit",
                      {"path": "e2e.txt", "old_str": "hello", "new_str": "hi"}, sid)
    assert ed.status == "SUCCESS"
    gp = execute_tool("s3", "file_grep", {"pattern": "hi", "path": "."}, sid)
    assert gp.status == "SUCCESS" and gp.output["match_count"] >= 1


def test_execute_tool_rejects_traversal():
    res = execute_tool("s9", "file_read", {"path": "../../../etc/passwd"}, "ft_trav_1")
    assert res.status == "FAILED"
    assert "沙箱" in (res.error or "")


def test_unknown_path_is_friendly_error():
    res = file_tool.read({"path": "ghost.txt"}, str(os.getcwd()))
    assert res["ok"] is False and "不存在" in res["error"]
