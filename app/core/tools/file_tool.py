"""FILETOOL/01：Claude Code 式通用文件工具（read / write / edit / grep）。

借鉴 learn-claude-code s02_tool_use：agent 的能力来自工具，通用文件读写是
代码类任务的骨架。本仓库此前只有 ``sql_query`` / ``python_analysis`` 这类
领域工具，模型无法直接读改沙箱里的文件（如 python 产出的 CSV、报告草稿）。

安全边界（硬约束，不靠开关）：
- 四个工具的 ``path`` 一律被 :func:`_safe_path` 解析并要求落在会话沙箱目录内，
  ``..`` / 绝对路径 / 指向沙箱外的 symlink 一律拒绝。词表无 WRITE 权限，
  写侧挂 COMPUTE（与 python_analysis 同级，沙箱内写）。
- 读侧有界：单次最多 ``_READ_MAX_BYTES``、``_READ_MAX_LINES`` 行，防大文件撑爆上下文。
- ``file_edit`` 要求 ``old_str`` 在文件内唯一命中，命中 0 或 >1 次均拒绝（Claude Code 语义）。

调用约定与其它 scratch 工具一致：``run(params, workdir)``，由 ``execute_tool``
传入 ``session_workdir(session_id)``。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# 读侧有界：256KB / 2000 行，单行超长截断。超出即报错并提示偏移续读，不静默截半行。
_READ_MAX_BYTES = 256 * 1024
_READ_MAX_LINES = 2000
_LINE_CHAR_CAP = 2000
# grep 扫描上限：文件数 / 单文件大小 / 命中条数，防大目录把工具拖死。
_GREP_MAX_FILES = 512
_GREP_MAX_FILE_BYTES = 2 * 1024 * 1024
_GREP_MAX_MATCHES = 200
# 二进制探测：出现 NUL 字节即视为二进制，不 read/grep。
_BIN_SNIFF = 8192

_READ_SPEC = {"path": {"type": "string"}, "offset": {"type": "integer"},
              "limit": {"type": "integer"}}
_WRITE_SPEC = {"path": {"type": "string"}, "content": {"type": "string"}}
_EDIT_SPEC = {"path": {"type": "string"}, "old_str": {"type": "string"},
              "new_str": {"type": "string"}, "replace_all": {"type": "boolean"}}
_GREP_SPEC = {"pattern": {"type": "string"}, "path": {"type": "string"},
              "glob": {"type": "string"}}


def _safe_path(workdir: str | None, raw: Any) -> tuple[Path | None, str | None]:
    """把模型给的 path 解析成沙箱内的绝对路径。

    返回 ``(resolved, error)``：合法时 error 为 None；越界时 resolved 为 None、
    error 给可读原因。``..`` / 绝对路径 / symlink 逃逸都在这里拦。
    """
    if workdir is None:
        return None, "缺少会话沙箱目录（workdir），无法定位文件"
    if not isinstance(raw, str) or not raw.strip():
        return None, "path 必须是非空字符串"
    try:
        base = Path(workdir).resolve()
    except OSError as exc:
        return None, f"沙箱目录不可用：{exc}"
    # 统一反斜杠，避免 Windows 下 "../x" 与 "..\\x" 走不同分支
    candidate = Path(raw.replace("\\", "/"))
    if candidate.is_absolute():
        return None, f"path 必须是沙箱内的相对路径，收到绝对路径：{raw}"
    resolved = (base / candidate).resolve()
    if resolved != base and not resolved.is_relative_to(base):
        return None, f"path 越出会话沙箱目录：{raw}"
    return resolved, None


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return b"\x00" in fh.read(_BIN_SNIFF)
    except OSError:
        return True


def read(params: dict[str, Any], workdir: str | None = None) -> dict[str, Any]:
    path, err = _safe_path(workdir, params.get("path"))
    if err:
        return {"ok": False, "error": err}
    assert path is not None
    if not path.is_file():
        return {"ok": False, "error": f"文件不存在或不是普通文件：{params.get('path')}"}
    size = path.stat().st_size
    if size > _READ_MAX_BYTES:
        return {"ok": False, "error": (f"文件过大（{size} 字节 > {_READ_MAX_BYTES}），"
                                       "请用 grep 定位或分段读取")}
    if _is_binary(path):
        return {"ok": False, "error": "疑似二进制文件，read 不支持"}
    offset = max(0, int(params.get("offset") or 0))
    limit = int(params.get("limit") or _READ_MAX_LINES)
    limit = min(max(1, limit), _READ_MAX_LINES)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"ok": False, "error": f"读取失败：{exc}"}
    total = len(lines)
    window = lines[offset:offset + limit]
    numbered = "\n".join(
        f"{offset + i + 1}\t{ln[:_LINE_CHAR_CAP]}" for i, ln in enumerate(window)
    )
    return {"ok": True, "path": params.get("path"), "total_lines": total,
            "offset": offset, "returned": len(window),
            "content": numbered}


def write(params: dict[str, Any], workdir: str | None = None) -> dict[str, Any]:
    path, err = _safe_path(workdir, params.get("path"))
    if err:
        return {"ok": False, "error": err}
    assert path is not None
    content = params.get("content")
    if not isinstance(content, str):
        return {"ok": False, "error": "content 必须是字符串"}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"写入失败：{exc}"}
    return {"ok": True, "path": params.get("path"), "bytes": len(content.encode("utf-8")),
            "lines": content.count("\n") + (0 if content.endswith("\n") or not content else 1)}


def edit(params: dict[str, Any], workdir: str | None = None) -> dict[str, Any]:
    path, err = _safe_path(workdir, params.get("path"))
    if err:
        return {"ok": False, "error": err}
    assert path is not None
    old = params.get("old_str")
    new = params.get("new_str")
    if not isinstance(old, str) or not isinstance(new, str):
        return {"ok": False, "error": "old_str 与 new_str 必须是字符串"}
    if not old:
        return {"ok": False, "error": "old_str 不能为空"}
    if not path.is_file():
        return {"ok": False, "error": f"文件不存在：{params.get('path')}"}
    if _is_binary(path):
        return {"ok": False, "error": "疑似二进制文件，edit 不支持"}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": f"读取失败：{exc}"}
    count = text.count(old)
    if count == 0:
        return {"ok": False, "error": "old_str 在文件中未命中"}
    if count > 1 and not params.get("replace_all"):
        return {"ok": False, "error": (f"old_str 命中 {count} 处，需唯一命中；"
                                       "请扩大上下文或设 replace_all=true")}
    updated = text.replace(old, new) if params.get("replace_all") else text.replace(old, new, 1)
    try:
        path.write_text(updated, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"写入失败：{exc}"}
    return {"ok": True, "path": params.get("path"), "replacements": count if params.get("replace_all") else 1}


def _iter_files(root: Path, glob: str | None) -> list[Path]:
    if root.is_file():
        return [root]
    pattern = glob or "**/*"
    pattern = pattern.replace("\\", "/")
    files: list[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        # glob 只匹配相对路径；** 跨目录，* 不跨
        if glob and not _glob_match(rel, pattern):
            continue
        files.append(p)
        if len(files) >= _GREP_MAX_FILES:
            break
    return files


def _glob_match(name: str, pattern: str) -> bool:
    return re.fullmatch(_glob_to_regex(pattern), name) is not None


def _glob_to_regex(pattern: str) -> str:
    out = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern[i:i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
            continue
        if ch == "?":
            out.append("[^/]")
            i += 1
            continue
        out.append(re.escape(ch))
        i += 1
    return "".join(out)


def grep(params: dict[str, Any], workdir: str | None = None) -> dict[str, Any]:
    pattern = params.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return {"ok": False, "error": "pattern 必须是非空字符串"}
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        return {"ok": False, "error": f"非法正则：{exc}"}
    root, err = _safe_path(workdir, params.get("path") or ".")
    if err:
        return {"ok": False, "error": err}
    assert root is not None
    if not root.exists():
        return {"ok": False, "error": f"路径不存在：{params.get('path') or '.'}"}
    matches: list[dict[str, Any]] = []
    truncated = False
    for fp in _iter_files(root, params.get("glob")):
        if _is_binary(fp) or fp.stat().st_size > _GREP_MAX_FILE_BYTES:
            continue
        try:
            for lineno, line in enumerate(fp.read_text(encoding="utf-8",
                                                        errors="replace").splitlines(), 1):
                if rx.search(line):
                    if len(matches) >= _GREP_MAX_MATCHES:
                        truncated = True
                        break
                    rel = fp.relative_to(root).as_posix()
                    matches.append({"file": rel, "line": lineno,
                                    "text": line.strip()[:_LINE_CHAR_CAP]})
        except OSError:
            continue
        if truncated:
            break
    return {"ok": True, "pattern": pattern, "matches": matches,
            "match_count": len(matches), "truncated": truncated}
