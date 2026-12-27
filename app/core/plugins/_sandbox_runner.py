"""Isolated runner for signed local plugins.

Executed as `python -I _sandbox_runner.py` in a subprocess (or inside a
network-less Docker container). The plugin code is passed on stdin; the runner
installs an audit hook that blocks network, subprocess, ctypes and filesystem
mutations outside the sandbox workdir. Plugin directories are read-only.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path

_BLOCKED_IMPORTS = {
    "socket", "subprocess", "ctypes", "multiprocessing", "http", "urllib",
    "requests", "ftplib", "smtplib", "telnetlib", "asyncio", "ssl",
    "mmap", "webbrowser", "pty", "fcntl", "resource",
}
_SENSITIVE = (".ssh", ".aws", ".env", "id_rsa", "passwd", "shadow", "system32\\config")

_ALWAYS_BLOCKED_EVENTS = {
    "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname",
    "subprocess.Popen", "os.system", "os.spawn", "os.exec", "os.posix_spawn",
    "os.fork", "os.kill", "os.putenv", "os.unsetenv", "os.startfile",
    "ctypes.dlopen", "ctypes.dlsym", "mmap.__new__",
}
_WRITE_EVENTS = {
    "os.remove", "os.unlink", "os.rename", "os.replace", "os.mkdir",
    "os.rmdir", "os.chmod", "os.chown", "os.truncate", "os.utime",
    "os.link", "os.symlink", "shutil.rmtree", "shutil.copyfile",
    "shutil.move", "shutil.copymode", "shutil.copystat", "shutil.copytree",
}
_READ_DIR_EVENTS = {"os.listdir", "os.scandir", "os.chdir"}


def _install_hook(workdir: Path, plugin_dir: Path) -> None:
    write_root = os.path.normcase(str(workdir.resolve()))
    read_roots = [write_root, os.path.normcase(str(plugin_dir.resolve()))]
    system_roots = [
        os.path.normcase(p) for p in (
            "/usr", "/lib", "/opt", sys.prefix, getattr(sys, "base_prefix", sys.prefix),
        ) if p
    ]

    def _norm(path: object) -> str | None:
        if path is None:
            return None
        try:
            raw = os.fsdecode(path) if isinstance(path, (bytes, bytearray)) else str(path)
            if not raw:
                return None
            return os.path.normcase(str(Path(raw).resolve()))
        except Exception:
            return None

    def _under(path: object, roots: list[str]) -> bool:
        p = _norm(path)
        if p is None:
            return False
        return any(p == root or p.startswith(root + os.sep) for root in roots)

    def _read_allowed(path: object) -> bool:
        if _under(path, read_roots):
            return True
        p = _norm(path)
        if p is None:
            return False
        if p in ("/dev/null", "/dev/urandom"):
            return True
        return any(p == root or p.startswith(root + os.sep) for root in system_roots)

    def _write_allowed(path: object) -> bool:
        return _under(path, [write_root])

    def _sensitive(path: object) -> bool:
        raw = os.fsdecode(path) if isinstance(path, (bytes, bytearray)) else str(path or "")
        low = raw.lower()
        return any(s in low for s in _SENSITIVE)

    def _is_write_open(mode: object, flags: object) -> bool:
        if isinstance(mode, str) and any(ch in mode for ch in ("w", "a", "x", "+")):
            return True
        if isinstance(flags, int):
            bits = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
            return bool(flags & bits)
        return False

    def hook(event: str, args: tuple) -> None:
        if event == "import":
            name = str(args[0] or "")
            if name.split(".")[0] in _BLOCKED_IMPORTS:
                raise PermissionError(f"import blocked: {name}")
            return
        if event in _ALWAYS_BLOCKED_EVENTS:
            raise PermissionError(f"operation blocked: {event}")
        if event == "open":
            path = args[0] if args else None
            mode = args[1] if len(args) > 1 else "r"
            flags = args[2] if len(args) > 2 else None
            if _sensitive(path):
                raise PermissionError(f"path blocked: {path}")
            if _is_write_open(mode, flags):
                if not _write_allowed(path):
                    raise PermissionError(f"write blocked: {path}")
            elif not _read_allowed(path):
                raise PermissionError(f"read blocked: {path}")
            return
        if event in _READ_DIR_EVENTS:
            path = args[0] if args else None
            if not _read_allowed(path):
                raise PermissionError(f"read blocked: {path}")
            return
        if event in _WRITE_EVENTS:
            paths = [a for a in args[:2] if isinstance(a, (str, bytes, bytearray, os.PathLike))]
            if not paths:
                raise PermissionError(f"operation blocked: {event}")
            for p in paths:
                if not _write_allowed(p):
                    raise PermissionError(f"write blocked: {p}")
            return

    sys.addaudithook(hook)


def main() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"invalid input: {exc}"}))
        return 0
    code = str(data.get("code") or "")
    filename = str(data.get("filename") or "plugin.py")
    payload = data.get("payload") or {}
    workdir = Path(data.get("workdir") or ".")
    plugin_dir = Path(data.get("plugin_dir") or workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    _install_hook(workdir, plugin_dir)
    namespace = {"__name__": "__plugin__", "__file__": filename, "payload": payload}
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(code, filename, "exec"), namespace, namespace)
            fn = namespace.get("run")
            result = fn(payload) if callable(fn) else None
        out = {"ok": True, "result": result, "logs": buf.getvalue()[-4000:]}
    except Exception as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "logs": buf.getvalue()[-4000:]}
    text = json.dumps(out, ensure_ascii=False, default=str)
    if len(text) > 200_000:
        text = json.dumps({"ok": False, "error": "plugin output too large"}, ensure_ascii=False)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
