"""Subprocess / Docker sandbox for signed local plugins."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

_RUNNER = Path(__file__).with_name("_sandbox_runner.py")


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        proc = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True, text=True, timeout=5,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _sandbox_settings() -> tuple[str, str]:
    try:
        from ...config import get_settings

        s = get_settings()
        return (
            str(getattr(s, "plugin_sandbox_mode", "subprocess") or "subprocess").lower(),
            str(getattr(s, "plugin_sandbox_image", "python:3.12-slim") or "python:3.12-slim"),
        )
    except Exception:
        return "subprocess", "python:3.12-slim"


def _parse_result(proc: subprocess.CompletedProcess, mode: str) -> dict[str, Any]:
    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        return {
            "ok": False,
            "error": (proc.stderr or "empty sandbox output")[-500:],
            "sandbox": True,
            "mode": mode,
        }
    try:
        result = json.loads(lines[-1])
    except Exception:
        return {
            "ok": False,
            "error": f"invalid sandbox output: {lines[-1][:200]}",
            "sandbox": True,
            "mode": mode,
        }
    result["sandbox"] = True
    result["mode"] = mode
    if proc.returncode != 0 and result.get("ok"):
        result = {
            "ok": False,
            "error": f"sandbox exited {proc.returncode}",
            "sandbox": True,
            "mode": mode,
        }
    return result


def _run_subprocess(request: dict[str, Any], workdir: Path, timeout_s: float) -> dict[str, Any]:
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
        return {"ok": False, "error": f"plugin timed out after {timeout_s}s",
                "sandbox": True, "mode": "subprocess"}
    except Exception as exc:
        return {"ok": False, "error": f"sandbox failed: {exc}",
                "sandbox": True, "mode": "subprocess"}
    return _parse_result(proc, "subprocess")


def _run_docker(request: dict[str, Any], workdir: Path, plugin_dir: Path,
                image: str, timeout_s: float) -> dict[str, Any]:
    if not _docker_available():
        return {
            "ok": False,
            "error": "docker 不可用，无法使用 plugin_sandbox_mode=docker",
            "sandbox": True,
            "mode": "docker",
        }
    try:
        workdir.chmod(0o777)
    except Exception:
        pass
    if plugin_dir == workdir:
        mounts = ["-v", f"{workdir}:/work:rw"]
        container_plugin_dir = "/work"
    else:
        mounts = ["-v", f"{workdir}:/work:rw", "-v", f"{plugin_dir}:/plugin:ro"]
        container_plugin_dir = "/plugin"
    request = dict(request)
    request["workdir"] = "/work"
    request["plugin_dir"] = container_plugin_dir
    name = f"da_plugin_{uuid.uuid4().hex[:8]}"
    cmd = [
        "docker", "run", "--rm", "--name", name,
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--network", "none",
        "--memory", "256m", "--cpus", "0.5", "--pids-limit", "64",
        "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=32m",
        "--user", "65534:65534",
        *mounts,
        "-v", f"{_RUNNER.resolve()}:/runner.py:ro",
        "-e", "PYTHONIOENCODING=utf-8",
        "-w", "/work",
        "-i", image, "python", "-I", "/runner.py",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(request, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=max(0.5, float(timeout_s or 5.0)),
        )
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(["docker", "stop", "-t", "1", name],
                           capture_output=True, timeout=10)
        except Exception:
            pass
        return {"ok": False, "error": f"plugin timed out after {timeout_s}s",
                "sandbox": True, "mode": "docker"}
    except Exception as exc:
        return {"ok": False, "error": f"docker sandbox failed: {exc}",
                "sandbox": True, "mode": "docker"}
    return _parse_result(proc, "docker")


def run_plugin_code(
    code: str,
    *,
    filename: str = "plugin.py",
    payload: dict[str, Any] | None = None,
    permissions: list[str] | None = None,
    plugin_dir: str | Path | None = None,
    timeout_s: float = 5.0,
    mode: str | None = None,
    image: str | None = None,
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
    configured_mode, configured_image = _sandbox_settings()
    selected = (mode or configured_mode or "subprocess").lower()
    selected_image = image or configured_image
    if selected == "auto":
        selected = "docker" if _docker_available() else "subprocess"
    try:
        if selected == "docker":
            return _run_docker(request, workdir, pdir, selected_image, timeout_s)
        if selected != "subprocess":
            return {
                "ok": False,
                "error": f"unknown plugin sandbox mode: {selected}",
                "sandbox": True,
                "mode": selected,
            }
        return _run_subprocess(request, workdir, timeout_s)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


__all__ = ["run_plugin_code"]
