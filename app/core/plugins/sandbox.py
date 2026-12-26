"""Subprocess sandbox for signed local plugins."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_RUNNER = Path(__file__).with_name("_sandbox_runner.py")


def run_plugin_code(
    code: str,
    *,
    filename: str = "plugin.py",
    payload: dict[str, Any] | None = None,
    permissions: list[str] | None = None,
    plugin_dir: str | Path | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    workdir = Path(tempfile.mkdtemp(prefix="da_plugin_"))
    pdir = Path(plugin_dir).resolve() if plugin_dir else workdir
    request = {
        "code": code,
        "filename": filename,
        "payload": payload or {},
        "permissions": list(permissions or []),
        "workdir": str(workdir),
        "plugin_dir": str(pdir),
    }
    env = {
        "PYTHONIOENCODING": "utf-8",
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": str(workdir),
        "TMP": str(workdir),
    }
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(_RUNNER)],
            input=json.dumps(request, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=max(0.5, float(timeout_s or 5.0)),
            cwd=str(workdir),
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"plugin timed out after {timeout_s}s", "sandbox": True}
    except Exception as exc:
        return {"ok": False, "error": f"sandbox failed: {exc}", "sandbox": True}
    finally:
        try:
            import shutil

            shutil.rmtree(workdir, ignore_errors=True)
        except Exception:
            pass
    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        return {"ok": False, "error": (proc.stderr or "empty sandbox output")[-500:], "sandbox": True}
    try:
        result = json.loads(lines[-1])
    except Exception:
        return {"ok": False, "error": f"invalid sandbox output: {lines[-1][:200]}", "sandbox": True}
    result["sandbox"] = True
    if proc.returncode != 0 and result.get("ok"):
        result = {"ok": False, "error": f"sandbox exited {proc.returncode}", "sandbox": True}
    return result


__all__ = ["run_plugin_code"]
