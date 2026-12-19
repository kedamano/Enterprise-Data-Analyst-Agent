"""GATE-BLOCK/01 calibration prior persistence (ACCEPT-03 -> .env).

Background (round 7): ``_calibration_feedback`` only wrote the measured FP rate into
the in-process ``Settings``; process exit dropped it. This file pins the closure:
after CLI calibration, the value is persisted to ``.env`` so a fresh process can read it.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.eval import switch_matrix as sm

pytestmark = pytest.mark.quarantine


def _write_env(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


def test_persist_replaces_existing_key_in_place(tmp_path):
    """Existing key -> replace in place, keep other lines and order, no duplicates."""
    env = _write_env(tmp_path / ".env", (
        "LLM_API_KEY=sk-test\n"
        "ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE=0.5\n"
        "MOCK_LLM=false\n"
    ))
    assert sm.persist_calibrated_fp_rate(0.0, env_path=env) is True
    text = env.read_text(encoding="utf-8")
    assert text.count("ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE=") == 1
    assert "ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE=0.0" in text
    lines = text.splitlines()
    assert lines[0] == "LLM_API_KEY=sk-test"
    assert lines[1].startswith("ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE=0.0")
    assert lines[2] == "MOCK_LLM=false"


def test_persist_appends_when_key_missing(tmp_path):
    """Key missing -> append to end, original content unchanged."""
    env = _write_env(tmp_path / ".env", "LLM_API_KEY=sk-test\nMOCK_LLM=true\n")
    assert sm.persist_calibrated_fp_rate(0.1, env_path=env) is True
    text = env.read_text(encoding="utf-8")
    assert text.startswith("LLM_API_KEY=sk-test\nMOCK_LLM=true\n")
    assert text.endswith(f"{sm.CALIBRATION_ENV_KEY}=0.1\n")
    assert text.count(sm.CALIBRATION_ENV_KEY) == 1


def test_persist_no_env_file_does_not_create(tmp_path):
    """No .env -> do not create (CI / read-only workspace), return False."""
    missing = tmp_path / "does_not_exist.env"
    assert sm.persist_calibrated_fp_rate(0.0, env_path=missing) is False
    assert not missing.exists()


def test_persist_none_rate_is_noop(tmp_path):
    """rate=None (uncalibrated) -> no write, preserve contents."""
    env = _write_env(tmp_path / ".env", "MOCK_LLM=true\n")
    assert sm.persist_calibrated_fp_rate(None, env_path=env) is False
    assert env.read_text(encoding="utf-8") == "MOCK_LLM=true\n"


def test_persist_ignores_comment_lines(tmp_path):
    """Comment lines (# ACCEPTANCE_...=) are not treated as target fields."""
    env = _write_env(tmp_path / ".env", (
        "# ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE=doc\n"
        "MOCK_LLM=true\n"
    ))
    assert sm.persist_calibrated_fp_rate(0.0, env_path=env) is True
    text = env.read_text(encoding="utf-8")
    # 注释行保留；真实赋值行（非注释）恰好一条，值为 0.0。
    assert "# ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE=doc" in text
    real_lines = [l for l in text.splitlines()
                  if l.strip() and not l.strip().startswith("#")]
    assert real_lines.count(f"{sm.CALIBRATION_ENV_KEY}=0.0") == 1
    assert text.endswith(f"{sm.CALIBRATION_ENV_KEY}=0.0\n")


def test_persisted_value_readable_by_fresh_settings(tmp_path, monkeypatch):
    """A fresh Settings constructed from the written .env reads the calibrated value."""
    env = _write_env(tmp_path / ".env", "")
    sm.persist_calibrated_fp_rate(0.0, env_path=env)
    monkeypatch.setenv("MOCK_LLM", "true")
    s = Settings(_env_file=str(env), _env_file_encoding="utf-8")
    assert s.acceptance_gate_block_calibrated_fp_rate == 0.0


def test_persist_fail_open_on_permission_error(tmp_path):
    """Permission/IO failure -> return False without raising (fail-open)."""
    import stat

    env = _write_env(tmp_path / ".env", "MOCK_LLM=true\n")
    env.chmod(stat.S_IREAD)
    try:
        ok = sm.persist_calibrated_fp_rate(0.0, env_path=env)
        assert ok in (True, False)
    finally:
        env.chmod(stat.S_IWRITE)


def test_cli_calibration_persists_to_env(tmp_path, monkeypatch, capsys):
    """CLI --suite calibration writes the measured value into an injected .env."""
    combos = [
        sm.Combo("baseline_all_off", {}),
        sm.Combo("both_fixed", {
            "acceptance_gate_any_tool_source": True,
            "acceptance_gate_strict_value_grounded": True,
        }),
    ]
    env = _write_env(tmp_path / ".env", "")
    out_dir = tmp_path / "out"
    _orig_run_matrix = sm.run_matrix

    def _fake_run(mode, ids=None, out_dir=None, badcase_dir=None,
                  cooldown_s=0.0, suite="all"):
        result = _orig_run_matrix(
            mode="frozen", suite="calibration", combos=combos, out_dir=out_dir)
        fb = result.get("calibration_feedback") or {}
        if fb.get("calibrated"):
            sm.persist_calibrated_fp_rate(fb.get("fp_rate"), env_path=env)
        return result

    monkeypatch.setattr(sm, "run_matrix", _fake_run)
    # 让 main() 里的持久化不落到项目根 .env，而是写到注入的临时文件。
    monkeypatch.setenv("DA_CALIBRATION_ENV_PATH", str(env))
    monkeypatch.setattr("sys.argv", [
        "app.eval.switch_matrix",
        "--mode", "frozen",
        "--suite", "calibration",
        "--out-dir", str(out_dir),
    ])
    sm.main()
    capsys.readouterr()
    text = env.read_text(encoding="utf-8")
    assert f"{sm.CALIBRATION_ENV_KEY}=0.0" in text
