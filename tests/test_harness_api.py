"""HARNESS API 端点契约测试。

钉住：开关关闭/mock 时如实返回 ``ok=False`` + ``switch``（"没接"而非"查过没结果"）；
开启后 goal_judge / subagent 真正驱动底层模块；读取类端点（tools/hooks）零依赖可观测。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings


@pytest.fixture()
def client():
    get_settings.cache_clear()
    from app.main import app
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _enable(monkeypatch, **flags):
    get_settings.cache_clear()
    s = get_settings()
    for k, v in flags.items():
        monkeypatch.setattr(s, k, v, raising=False)
    return s


# --------------------------------------------------------------------------- #
# 读取类：工具注册表 / hooks 可观测（零依赖，不碰 LLM）
# --------------------------------------------------------------------------- #
class TestReadEndpoints:
    def test_tools_lists_builtin_registry(self, client):
        r = client.get("/api/v1/harness/tools")
        assert r.status_code == 200
        body = r.json()
        names = {t["name"] for t in body["tools"]}
        # 内置工具齐全，且可规划性/绑定态如实暴露
        for n in ("sql_query", "python_analysis", "schema_search"):
            assert n in names
        assert all("plannable" in t and "bound" in t for t in body["tools"])

    def test_tools_marks_generate_report_not_plannable(self, client):
        r = client.get("/api/v1/harness/tools")
        by_name = {t["name"]: t for t in r.json()["tools"]}
        assert by_name["generate_report"]["plannable"] is False
        assert by_name["sql_query"]["plannable"] is True

    def test_hooks_reports_registered_count(self, client):
        from app.core.harness import hooks
        hooks.unregister_all()
        hooks.register_hook(hooks.HookEvent.PRE_TOOL_USE, lambda p: None)
        r = client.get("/api/v1/harness/hooks")
        assert r.status_code == 200
        assert r.json()["events"]["PreToolUse"] == 1
        hooks.unregister_all()


# --------------------------------------------------------------------------- #
# Goal 判官：开关/mock 如实暴露；开启后真正驱动 judge_goal
# --------------------------------------------------------------------------- #
class TestGoalJudgeEndpoint:
    def test_disabled_returns_switch(self, client):
        r = client.post("/api/v1/harness/goal-judge",
                        json={"goal": "g", "user_query": "q"})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert body["switch"] == "goal_judge_enabled"

    def test_empty_goal_rejected(self, client, monkeypatch):
        _enable(monkeypatch, goal_judge_enabled=True, mock_llm=False,
                llm_api_key="x")
        r = client.post("/api/v1/harness/goal-judge",
                        json={"goal": " ", "user_query": " "})
        assert r.json()["ok"] is False
        assert "不能同时为空" in r.json()["error"]

    def test_enabled_drives_judge(self, client, monkeypatch):
        _enable(monkeypatch, goal_judge_enabled=True, mock_llm=False,
                llm_api_key="x")

        class _Fake:
            def complete(self, system, user, stage="", json_mode=False,
                         temperature=None):
                return ('{"satisfied": false, "confidence": 0.7, '
                        '"reasons": ["缺对比"], "missing": ["环比"], '
                        '"next_objectives": ["补环比"]}')

        import app.infrastructure.llm.router as router
        monkeypatch.setattr(router, "_llm", _Fake(), raising=False)
        r = client.post("/api/v1/harness/goal-judge", json={
            "goal": "诊断营收下滑", "user_query": "为什么营收下滑",
            "findings": ["营收同比下降"]})
        body = r.json()
        assert body["ok"] is True
        v = body["verdict"]
        assert v["satisfied"] is False
        assert "环比" in v["missing"]


# --------------------------------------------------------------------------- #
# 子 agent：开关/mock 如实暴露；开启后真正驱动 run_subagent
# --------------------------------------------------------------------------- #
class TestSubagentEndpoint:
    def test_run_disabled_returns_switch(self, client):
        r = client.post("/api/v1/harness/subagents/run",
                        json={"task_brief": "评审", "name": "rev"})
        assert r.json()["ok"] is False
        assert r.json()["switch"] == "subagent_delegation_enabled"

    def test_delegate_disabled_returns_switch(self, client):
        r = client.post("/api/v1/harness/subagents/delegate",
                        json={"tasks": [{"task_brief": "a"}]})
        assert r.json()["ok"] is False
        assert r.json()["switch"] == "subagent_delegation_enabled"

    def test_run_enabled_drives_subagent(self, client, monkeypatch):
        _enable(monkeypatch, subagent_delegation_enabled=True, mock_llm=False,
                llm_api_key="x")

        class _Fake:
            def complete(self, system, user, stage="", json_mode=False,
                         temperature=None):
                return '{"verdict": "ok", "confidence": 0.8}'

        import app.infrastructure.llm.router as router
        monkeypatch.setattr(router, "_llm", _Fake(), raising=False)
        r = client.post("/api/v1/harness/subagents/run", json={
            "name": "rev", "task_brief": "独立评审该报告",
            "persona": "严谨的评审", "tier": "light"})
        body = r.json()
        assert body["ok"] is True
        assert body["result"] == {"verdict": "ok", "confidence": 0.8}
        assert body["name"] == "rev"

    def test_delegate_isolates_single_failure(self, client, monkeypatch):
        _enable(monkeypatch, subagent_delegation_enabled=True, mock_llm=False,
                llm_api_key="x")

        class _Fake:
            def complete(self, system, user, stage="", json_mode=False,
                         temperature=None):
                return "not-json"  # 触发解析失败（fail-open ok=False）

        import app.infrastructure.llm.router as router
        monkeypatch.setattr(router, "_llm", _Fake(), raising=False)
        r = client.post("/api/v1/harness/subagents/delegate", json={"tasks": [
            {"name": "a", "task_brief": "任务A"},
            {"name": "b", "task_brief": "任务B"},
        ]})
        body = r.json()
        assert body["ok"] is True
        assert body["total"] == 2
        assert all(res["ok"] is False for res in body["results"])
