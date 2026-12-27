"""Plugin sandbox boundary tests: filesystem, process, network and mode fallback."""
from __future__ import annotations

from pathlib import Path

from app.core.plugins import sandbox


def _run(code: str, *, plugin_dir: Path | None = None, mode: str | None = None):
    return sandbox.run_plugin_code(
        code,
        payload={},
        plugin_dir=plugin_dir,
        timeout_s=5,
        mode=mode,
    )


def test_plugin_can_write_inside_workdir():
    res = _run(
        "def run(payload):\n"
        "    with open('artifact.txt', 'w', encoding='utf-8') as f:\n"
        "        f.write('ok')\n"
        "    return 'written'\n"
    )
    assert res["ok"] is True, res
    assert res["result"] == "written"
    assert res["mode"] == "subprocess"


def test_plugin_cannot_delete_outside_workdir(tmp_path: Path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    code = (
        "import os\n"
        "def run(payload):\n"
        f"    os.remove({str(victim)!r})\n"
        "    return 'deleted'\n"
    )
    res = _run(code)
    assert res["ok"] is False
    assert "blocked" in res["error"]
    assert victim.exists()


def test_plugin_cannot_write_plugin_dir(tmp_path: Path):
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    target = plugin_dir / "tamper.txt"
    code = (
        "def run(payload):\n"
        f"    open({str(target)!r}, 'w').write('x')\n"
        "    return 'written'\n"
    )
    res = _run(code, plugin_dir=plugin_dir)
    assert res["ok"] is False
    assert "blocked" in res["error"]
    assert not target.exists()


def test_plugin_cannot_read_outside_workdir(tmp_path: Path):
    secret = tmp_path / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")
    code = (
        "def run(payload):\n"
        f"    return open({str(secret)!r}).read()\n"
    )
    res = _run(code)
    assert res["ok"] is False
    assert "blocked" in res["error"]


def test_plugin_cannot_list_outside_workdir(tmp_path: Path):
    code = (
        "import os\n"
        "def run(payload):\n"
        f"    return os.listdir({str(tmp_path)!r})\n"
    )
    res = _run(code)
    assert res["ok"] is False
    assert "blocked" in res["error"]


def test_plugin_cannot_mutate_environment():
    code = (
        "import os\n"
        "def run(payload):\n"
        "    os.environ['DA_PLUGIN_ESCAPE'] = '1'\n"
        "    return 'ok'\n"
    )
    res = _run(code)
    assert res["ok"] is False
    assert "blocked" in res["error"]


def test_docker_mode_fails_loudly_when_unavailable(monkeypatch):
    monkeypatch.setattr(sandbox, "_docker_available", lambda: False)
    res = _run("def run(payload):\n    return 1\n", mode="docker")
    assert res["ok"] is False
    assert res["mode"] == "docker"
    assert "docker" in res["error"].lower()


def test_auto_mode_falls_back_to_subprocess(monkeypatch):
    monkeypatch.setattr(sandbox, "_docker_available", lambda: False)
    res = _run("def run(payload):\n    return 2\n", mode="auto")
    assert res["ok"] is True
    assert res["result"] == 2
    assert res["mode"] == "subprocess"
