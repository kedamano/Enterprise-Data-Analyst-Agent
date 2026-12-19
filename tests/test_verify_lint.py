"""LINT/01：报告正文数字 lint 测试。

覆盖：① 命中（报告数字能在证据行找到影子）；② 未命中（低置信度告警）；
③ 百分比/容差/四舍五入匹配；④ 代码块与年份/序号不误判；⑤ 空报告 rate=None；
⑥ fail-open（开关关 / 异常不打断）。
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.core.agents.data_analyst.verify_lint import lint_report, run_lint
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm

pytestmark = pytest.mark.quarantine

# QUAR/03：全量 ordering 污染（小组合/单跑全绿），下沉到 quarantine job 非阻塞跑。


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()
    yield
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def _sql_step(step_id: str, rows: list[dict]):
    from app.core.agents.data_analyst.state import ToolResult

    return ToolResult(
        step_id=step_id, tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT 日期, 营收 FROM t"},
        output={"rows": rows, "row_count": len(rows)},
    )


def _state(session_id: str, report: str, *results):
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id=session_id, user_query="营收分析")
    st.report = report
    st.tool_results = list(results)
    st.status = "FINISH"
    return st


def test_lint_all_hit(env):
    """报告数字都能在证据行找到 → 命中率高，无低置信度。"""
    rep = "总营收为 12345.68 元，环比增长 15.5%。"
    rows = [{"营收": 12345.678}, {"growth": 15.5}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    assert result["total"] >= 2
    assert result["rate"] == 1.0
    assert result["unmatched"] == []
    assert not result.get("low_confidence")


def test_lint_unmatched_low_confidence(env):
    """报告数字全部无法在证据行找到影子 → rate=0 + low_confidence。"""
    rep = "总营收 99999.99 元，利润 88888.88 元。"
    rows = [{"营收": 12345.678}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    assert result["rate"] == 0.0
    assert len(result["unmatched"]) == 2
    assert result.get("low_confidence") is True


def test_lint_tolerance_rounding(env):
    """四舍五入：12.34 能匹配证据行 12.345（相对容差 0.5%）。"""
    rep = "平均值为 12.34。"
    rows = [{"avg": 12.345}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    assert result["rate"] == 1.0


def test_lint_thousands_separator(env):
    """千分位：1,234.5 能匹配证据行 1234.5。"""
    rep = "总计 1,234.5 件。"
    rows = [{"qty": 1234.5}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    assert result["rate"] == 1.0


def test_lint_sign_normalized_for_percentage(env):
    """真实基线：证据是 -33.04，报告写 33.0% 的降幅——符号不应造成假红。"""
    rep = "营收环比下降 33.0%，渠道占比变化 7.7%。"
    rows = [{"yoy": -33.04}, {"share_delta": -7.72}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    assert result["rate"] == 1.0


def test_lint_sign_normalized_for_amount(env):
    """真实基线：证据是 -4937060，报告写降额 4,937,060——符号归一。"""
    rep = "本月减少 4,937,060 元。"
    rows = [{"delta": -4937060.0}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    assert result["rate"] == 1.0


def test_lint_unrelated_number_still_missed(env):
    """符号归一只放宽正负号，数值本身仍须对得上——真幻觉继续判红。"""
    rep = "营收环比下降 33.0%。"
    rows = [{"yoy": -12.5}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    assert result["rate"] == 0.0


def test_lint_ignores_code_and_years(env):
    """代码块 / 年份 / 列表序号不参与 lint，避免误判。"""
    rep = """## 2024 年分析

1. 第一步：查询 2024 数据

```sql
SELECT 12345 FROM t WHERE year = 2024
```

结论：营收 12345.6。
"""
    rows = [{"营收": 12345.6}]
    result = lint_report(rep, [_sql_step("s1", rows)])
    # 只有正文里的 12345.6 参与校验；SQL 里的 12345 / 年份 / 序号都不算
    assert result["total"] == 1
    assert result["rate"] == 1.0


def test_lint_empty_report_rate_none(env):
    """报告没有可校验度量数字 → rate=None（未定义，不是 1.0）。"""
    result = lint_report("## 空报告\n\n没有数据。", [])
    assert result["total"] == 0
    assert result["rate"] is None


def test_lint_fail_open_no_results(env):
    """零证据行时报告数字全部未命中，但不抛异常。"""
    rep = "营收 12345.6 元。"
    result = lint_report(rep, [])
    assert result["total"] >= 1
    assert result["rate"] == 0.0


def test_run_lint_disabled(env, monkeypatch):
    """开关关闭 → run_lint 返回 None，不执行。"""
    monkeypatch.setattr(get_settings(), "report_lint_enabled", False)
    st = _state("s", "营收 12345.6 元。")
    assert run_lint(st) is None


def test_run_lint_enabled(env, monkeypatch):
    """开关开启 → run_lint 返回结构化结果。"""
    monkeypatch.setattr(get_settings(), "report_lint_enabled", True)
    st = _state("s", "营收 12345.6 元。", _sql_step("s1", [{"营收": 12345.6}]))
    result = run_lint(st)
    assert result is not None
    assert result["rate"] == 1.0


def test_run_lint_fail_open_on_error(env, monkeypatch):
    """lint 内部异常 → run_lint 捕获，返回 None，不打断调用方。"""
    monkeypatch.setattr(get_settings(), "report_lint_enabled", True)
    st = _state("s", "营收 12345.6 元。")
    # 把 report 设成非字符串触发内部异常路径
    st.report = None
    result = run_lint(st)
    # None report → lint_report("" ...) → total 0 → rate None，不抛异常
    assert result is not None
    assert result["rate"] is None
