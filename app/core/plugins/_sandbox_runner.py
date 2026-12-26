"""Isolated runner for signed local plugins.

Executed as `python -I _sandbox_runner.py` in a subprocess. The plugin code is
passed on stdin; the runner installs an audit hook that blocks network,
subprocess and filesystem writes outside the sandbox workdir.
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
}
_SENSITIVE = (".ssh", ".env", "id_rsa", "passwd", "shadow", "system32\\config")


def _install_hook(workdir: Path, plugin_dir: Path) -> None:
    allowed = [str(workdir.resolve()), str(plugin_dir.resolve())]

    def _allowed(path: str) -> bool:
        try:
            p = str(Path(path).resolve())
        except Exception:
            return False
        return any(p == root or p.startswith(root + os.sep) for root in allowed)

    def hook(event: str, args: tuple) -> None:
        if event == "import":
            name = str(args[0] or "")
            if name.split(".")[0] in _BLOCKED_IMPORTS:
                raise PermissionError(f"import blocked: {name}")
        elif event in ("socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname"):
            raise PermissionError("network access blocked")
        elif event in ("subprocess.Popen", "os.system", "os.spawn", "os.exec", "os.posix_spawn"):
            raise PermissionError("subprocess blocked")
        elif event in ("ctypes.dlopen", "ctypes.dlsym"):
            raise PermissionError("ctypes blocked")
        elif event == "open":
            path = str(args[0] or "")
            mode = str(args[1] or "r")
            low = path.lower()
            if any(s in low for s in _SENSITIVE):
                raise PermissionError(f"path blocked: {path}")
            if any(ch in mode for ch in ("w", "a", "x", "+")) and not _allowed(path):
                raise PermissionError(f"write blocked: {path}")
            if not _allowed(path) and not low.startswith(("/usr", "/lib", "/opt", sys.prefix.lower())):
                raise PermissionError(f"read blocked: {path}")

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
