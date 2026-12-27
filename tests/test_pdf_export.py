"""PDF 报告导出契约测试：格式校验、HTML 渲染、可选依赖降级。"""
from __future__ import annotations

import pytest

from app.api.routes import export as export_mod


@pytest.fixture(autouse=True)
def _reset_settings():
    from app.config import get_settings
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_markdown_to_html_basic():
    html = export_mod._markdown_to_html(
        "# 标题\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n- 要点\n\n正文")
    assert "<h1>" in html
    assert "<table" in html
    assert "<li>" in html


def test_markdown_to_html_escapes():
    html = export_mod._markdown_to_html("<script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_pdf_disabled_returns_501(monkeypatch):
    from fastapi import HTTPException
    from app.config import get_settings
    monkeypatch.setenv("PDF_EXPORT_ENABLED", "false")
    get_settings.cache_clear()
    # 直接走内部函数：开关关时端点应抛 501
    # 这里只验证门禁逻辑，不触发真实依赖
    # 通过 import 一个假 state 来跑 analyze_export 会需要 HTTP 上下文，故单测门禁分支
    # 用 monkeypatch 模拟 _principal_check 与 _load_state，让流程走到 format 校验
    import app.api.routes.export as exp
    original_principal = exp._principal_check
    original_load = exp._load_state

    class FakeState:
        report = "# x"
        session_id = "s1"
        context = type("C", (), {"objective": "q"})()
        user_query = "q"
        status = "done"
        tool_results = []
        plan = None
        error = None

    exp._principal_check = lambda sid: None
    exp._load_state = lambda sid: FakeState()
    try:
        with pytest.raises(HTTPException) as ei:
            exp.analyze_export("s1", format="pdf", masked="1")
        assert ei.value.status_code == 501
        assert "未启用" in str(ei.value.detail)
    finally:
        exp._principal_check = original_principal
        exp._load_state = original_load


def test_pdf_enabled_but_no_dep_returns_501(monkeypatch):
    from fastapi import HTTPException
    import app.api.routes.export as exp
    from app.config import get_settings
    monkeypatch.setenv("PDF_EXPORT_ENABLED", "true")
    get_settings.cache_clear()
    original_principal = exp._principal_check
    original_load = exp._load_state

    class FakeState:
        report = "# x"
        session_id = "s1"
        context = type("C", (), {"objective": "q"})()
        user_query = "q"
        status = "done"
        tool_results = []
        plan = None
        error = None

    exp._principal_check = lambda sid: None
    exp._load_state = lambda sid: FakeState()
    try:
        with pytest.raises(HTTPException) as ei:
            exp.analyze_export("s1", format="pdf", masked="1")
        assert ei.value.status_code == 501
        assert "可选依赖" in str(ei.value.detail)
    finally:
        exp._principal_check = original_principal
        exp._load_state = original_load
