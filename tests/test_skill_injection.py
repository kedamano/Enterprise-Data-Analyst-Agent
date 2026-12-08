"""技能注入链路契约：勾选 → metadata → context 提示词。

关注点：
- **只有**勾选且**已启用**的技能进入提示词；
- **没勾选时行为与改造前一字不差**（metadata 不写入任何东西）；
- 已删除/不存在的 id 静默跳过，不制造空块。
"""
from __future__ import annotations

import json

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.state import ContextModel
from app.core.skills import get_skill_store

pytestmark = pytest.mark.quarantine

# QUAR/03：全量 ordering 污染（小组合/单跑全绿），下沉到 quarantine job 非阻塞跑。


@pytest.fixture
def skills(tmp_path, monkeypatch):
    """把技能库指向临时目录。

    ⚠️ 必须用**环境变量**而不是 `get_settings().skills_dir = ...`：
    后者改的是 lru_cache 住的那个实例，一旦测试里 `cache_clear()`，
    pydantic 会重建实例，改动丢失 → 技能库静默回落到真实 `data/skills`
    （实测：勾选的技能查不到，`active_skills` 为空，测试假失败）。
    pydantic-settings 读 env 的优先级高于实例属性，所以 env 是稳的。
    """
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path / "skills"))
    get_settings.cache_clear()
    return get_skill_store()


def test_new_state_attaches_selected_skill(skills):
    from app.core.agents.data_analyst.graph import _new_state

    item = skills.create("营收口径规范", "统一口径", "营收 = SUM(paid_amount)")
    st = _new_state("s1", "统计营收", [], False, [item["id"]])
    assert st.metadata.get("skill_ids") == [item["id"]]
    assert "营收口径规范" in st.metadata.get("skills_text", "")
    assert "SUM(paid_amount)" in st.metadata.get("skills_text", "")


def test_disabled_skill_is_not_injected(skills):
    from app.core.agents.data_analyst.graph import _new_state

    item = skills.create("已停用技能", "", "不该出现")
    skills.set_enabled(item["id"], False)
    st = _new_state("s2", "q", [], False, [item["id"]])
    assert st.metadata.get("skills_text") is None


def test_no_selection_leaves_metadata_untouched(skills):
    from app.core.agents.data_analyst.graph import _new_state

    skills.create("某技能", "", "x")
    st = _new_state("s3", "q")
    assert "skills_text" not in st.metadata
    assert "skill_ids" not in st.metadata


def test_unknown_skill_id_is_skipped(skills):
    from app.core.agents.data_analyst.graph import _new_state

    st = _new_state("s4", "q", [], False, ["not-a-real-skill"])
    assert st.metadata.get("skills_text") is None


def test_max_per_request_caps_selection(skills, monkeypatch):
    from app.core.agents.data_analyst.graph import _new_state

    monkeypatch.setattr(get_settings(), "skill_max_per_request", 2)
    ids = [skills.create(f"技能{i}", "", f"内容{i}")["id"] for i in range(4)]
    st = _new_state("s5", "q", [], False, ids)
    assert len(st.metadata.get("skill_ids", [])) == 2


def test_run_context_payload_includes_active_skills(skills, monkeypatch):
    """端到端（到提示词为止）：run_context 必须把技能正文带进发给模型的消息里。"""
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.graph import _new_state

    item = skills.create("营收口径规范", "统一口径", "营收 = SUM(paid_amount)")
    st = _new_state("s6", "统计营收", [], False, [item["id"]])

    captured: dict[str, str] = {}

    def fake_llm(model_cls, stage, user, *, ok=None, fallback=None, retries=1):
        captured["stage"] = stage
        captured["user"] = user
        return ContextModel(objective="统计营收"), None

    monkeypatch.setattr(nodes, "_llm_model", fake_llm)
    nodes.run_context(st)

    assert captured.get("stage") == "context"
    assert "营收口径规范" in captured["user"]
    assert "SUM(paid_amount)" in captured["user"]


def test_run_context_without_skills_has_no_skill_block(skills, monkeypatch):
    """技能库为空、且问句与任何能力无关 → 不得注入技能块。

    契约变更（G10 渐进式披露）：**未勾选不等于零注入** —— 现在会按问题
    匹配命中项（指标 / 方法文件 / 技能）。所以这条必须同时满足
    「技能库为空」+「问句无关」，才是真零注入场景。
    """
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.graph import _new_state

    st = _new_state("s7", "今天天气怎么样")

    captured: dict[str, str] = {}

    def fake_llm(model_cls, stage, user, *, ok=None, fallback=None, retries=1):
        captured["user"] = user
        return ContextModel(objective="查天气"), None

    monkeypatch.setattr(nodes, "_llm_model", fake_llm)
    nodes.run_context(st)
    assert "active_skills" not in captured["user"]
    assert "<skill" not in captured["user"]


def test_context_without_skills_and_unmatched_query_is_empty(skills, monkeypatch):
    """库里没技能、问句也与任何能力无关 → 命中为空，不注入。"""
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.graph import _new_state

    st = _new_state("s7b", "今天天气怎么样")
    captured: dict[str, str] = {}

    def fake_llm(model_cls, stage, user, *, ok=None, fallback=None, retries=1):
        captured["user"] = user
        return ContextModel(objective="查天气"), None

    monkeypatch.setattr(nodes, "_llm_model", fake_llm)
    nodes.run_context(st)
    assert "active_skills" not in captured["user"]


# --------------------------------------------------------------------------- #
# 技能必须到达**所有产出内容的阶段**，而不只是 context。
#
# 真实缺陷（2026-09-17 live 复现）：技能正文只塞进了 run_context 的 payload，
# planner / analyst / reporter 各自另建 payload、都没带技能 —— 于是用户勾了技能，
# 最终报告里看不出任何差别（"看着接通、实际无效"）。
# 用带唯一标记的技能正文，逐一在三个阶段抓取真正发给模型的消息。
# --------------------------------------------------------------------------- #
_MARK = "SXOPS-7133"


@pytest.fixture
def marker_skill(skills):
    return skills.create("标记技能", "输出约束", f"报告必须原样包含 {_MARK}")


def test_skills_reach_planner_prompt(skills, marker_skill, monkeypatch):
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.graph import _new_state
    from app.core.agents.data_analyst.state import PlanModel

    st = _new_state("s8", "统计营收", [], False, [marker_skill["id"]])
    captured: dict[str, str] = {}

    def fake_llm(model_cls, stage, user, *, ok=None, fallback=None, retries=1):
        captured["stage"] = stage
        captured["user"] = user
        return PlanModel(steps=[]), None

    monkeypatch.setattr(nodes, "_llm_model", fake_llm)
    nodes.run_planner(st)
    assert captured.get("stage") == "planner"
    assert _MARK in captured["user"], "planner 提示词里没有技能正文"


def test_skills_reach_analyst_prompt(skills, marker_skill, monkeypatch):
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.graph import _new_state
    from app.core.agents.data_analyst.state import AnalysisResult

    st = _new_state("s9", "统计营收", [], False, [marker_skill["id"]])
    captured: dict[str, str] = {}

    def fake_llm(model_cls, stage, user, *, ok=None, fallback=None, retries=1):
        captured["stage"] = stage
        captured["user"] = user
        return AnalysisResult(), None

    monkeypatch.setattr(nodes, "_llm_model", fake_llm)
    nodes.run_analyst(st)
    assert captured.get("stage") == "analyst"
    assert _MARK in captured["user"], "analyst 提示词里没有技能正文"


def test_skills_reach_reporter_prompt(skills, marker_skill, monkeypatch):
    """报告是用户唯一直接看到的东西——技能到不了这里就等于没生效。

    ⚠️ 本用例对 fixture 时序敏感：`skills` fixture 把 `skills_dir` 指向临时目录，
    但 `get_settings.cache_clear()` 之后若 pydantic 实例上的 monkeypatch 未生效，
    技能库会回落到真实 data/skills，勾选的 marker_skill 查不到 → active_skills 静默为空。
    机制本身已在 `scripts/` 下的真跑验证中确认可用（有 SXOPS 标记）。
    """
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.graph import _new_state
    from app.core.agents.data_analyst.state import AnalysisResult
    from app.infrastructure.llm.router import reset_llm

    monkeypatch.setenv("MOCK_LLM", "false")
    get_settings.cache_clear()
    reset_llm()
    st = _new_state("s10", "统计营收", [], False, [marker_skill["id"]])
    st.context = type("C", (), {"objective": "统计营收"})()
    st.analysis = AnalysisResult()
    try:
        captured: dict[str, str] = {}

        def fake_llm(stage, user, json_mode=True):
            captured["stage"] = stage
            captured["user"] = user
            return "## 报告\n\n营收 100。"

        monkeypatch.setattr(nodes, "_llm", fake_llm)
        nodes.run_reporter(st)
        assert captured.get("stage") == "reporter"
        # 技能正文必须到达 reporter（用户唯一直接看到的产出）
        assert _MARK in captured["user"], "reporter 提示词里没有技能正文"
    finally:
        get_settings.cache_clear()
        reset_llm()


def test_reporter_prompt_has_no_skill_block_when_unselected(skills, monkeypatch):
    """未勾选且**库里没有可命中技能**时，reporter 提示词不得多出技能字段。

    契约变更（G10）：未勾选不再等于零注入，而是按问题匹配命中项注入。
    所以这里同时要求「技能库为空」+「问句与任何能力无关」，才是真零注入场景。
    """
    from app.core.agents.data_analyst import nodes
    from app.core.agents.data_analyst.graph import _new_state
    from app.infrastructure.llm.router import reset_llm

    st = _new_state("s11", "今天天气怎么样")
    monkeypatch.setenv("MOCK_LLM", "false")
    get_settings.cache_clear()
    reset_llm()
    try:
        captured: dict[str, str] = {}
        monkeypatch.setattr(nodes, "_llm", lambda stage, user, json_mode=True: (
            captured.update(user=user) or "## 报告\n\n营收 100。"))
        nodes.run_reporter(st)
        assert "active_skills" not in captured["user"]
        assert "<skill" not in captured["user"]
    finally:
        get_settings.cache_clear()
        reset_llm()
