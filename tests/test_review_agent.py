"""REVIEW/01：同行评审子 Agent（第二意见）。

覆盖：关闭时跳过、Mock 时跳过、正常解析、畸形输出 fail-open、
渲染成 Markdown 小节。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.review import (
    _parse_review,
    render_review_block,
    run_review,
)

pytestmark = pytest.mark.quarantine

# QUAR/03：全量 ordering 污染（小组合/单跑全绿），下沉到 quarantine job 非阻塞跑。


def _state(report="## 报告\n正文"):
    return SimpleNamespace(
        report=report, session_id="s", metadata={},
        tool_results=[], analysis=SimpleNamespace(findings=[]),
    )


def _force_mock(monkeypatch, value):
    """``use_mock_llm`` 是只读 property，需在类上替换才能控制其值。"""
    monkeypatch.setattr(type(get_settings()), "use_mock_llm",
                        property(lambda self: value))


def test_parse_review_normal():
    parsed = _parse_review(json.dumps({
        "verdict": "approve", "issues": [], "suggestions": ["ok"], "confidence": 0.8,
    }))
    assert parsed["verdict"] == "approve"
    assert parsed["confidence"] == 0.8


def test_parse_review_tolerates_code_fence_and_extra_text():
    raw = "以下是评审：\n```json\n" + json.dumps({"verdict": "revise", "issues": [{"type": "overclaim", "detail": "d", "severity": "high"}], "confidence": 1.5}) + "\n```"
    parsed = _parse_review(raw)
    assert parsed["verdict"] == "revise"
    assert parsed["confidence"] == 1.0, "置信度越界被夹到 [0,1]"


def test_parse_review_garbage_returns_none():
    assert _parse_review("") is None
    assert _parse_review("不是 JSON") is None
    assert _parse_review(json.dumps({"no_verdict": True})) is None


def test_run_review_disabled_by_default(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_enabled", False)
    assert run_review(_state()) is None


def test_run_review_skips_on_mock(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_enabled", True)
    _force_mock(monkeypatch, True)
    assert run_review(_state()) is None


def test_run_review_fail_open_on_llm_error(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_enabled", True)
    _force_mock(monkeypatch, False)

    class Boom:
        def complete(self, *a, **kw):
            raise RuntimeError("llm down")

    import app.core.agents.data_analyst.review as rv
    monkeypatch.setattr(rv, "get_llm", lambda: Boom())
    assert run_review(_state()) is None, "LLM 失败应 fail-open 返回 None"


def test_run_review_parses_llm_output(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_enabled", True)
    _force_mock(monkeypatch, False)

    class FakeLLM:
        def complete(self, system, user, stage="", json_mode=True):
            assert stage == "reviewer"
            return json.dumps({"verdict": "approve_with_notes", "issues": [], "suggestions": ["补一行口径"], "confidence": 0.7})

    import app.core.agents.data_analyst.review as rv
    monkeypatch.setattr(rv, "get_llm", lambda: FakeLLM())
    out = run_review(_state())
    assert out["verdict"] == "approve_with_notes"
    assert out["suggestions"] == ["补一行口径"]


def test_render_review_block_contains_verdict_and_issues():
    md = render_review_block({
        "verdict": "revise",
        "issues": [{"type": "unsupported_claim", "detail": "无证据支撑", "severity": "high"}],
        "suggestions": ["补证据"],
        "confidence": 0.6,
    })
    assert "同行评审" in md
    assert "建议修订" in md
    assert "无证据支撑" in md
