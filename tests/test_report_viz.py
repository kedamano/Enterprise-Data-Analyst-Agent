"""VIZ/01-03：报告强制配图 + 结构化可视化报告端点 + 交互式 chart_spec。

断在哪：图能否出现此前完全取决于 Planner 是否调度 `visualization` 工具，
于是"偶尔有图"；报告本体只是一段 Markdown，前端没法渲染成仪表板。
本卡验证：① Reporter 定稿后能基于**真实证据行**自动补图；②
`/analyze/report/viz` 返回 {metrics, charts[], table, summary} 结构化 JSON；
③ viz_tool 额外产出结构化 chart_spec（类型+数据）供前端交互渲染。
"""
from __future__ import annotations

import base64

import pytest

from app.config import get_settings
from app.core.memory import short_term
from app.infrastructure.llm.router import reset_llm

# 1x1 透明 PNG —— FileResponse 要能当图片读出去
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "ck"))
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()
    workdir = tmp_path / "work"
    workdir.mkdir()
    monkeypatch.setattr("app.core.tools.session_workdir", lambda sid: workdir)
    yield workdir
    get_settings.cache_clear()
    reset_llm()
    short_term._store.clear()


def _sql_step(step_id: str, rows: list[dict]) -> object:
    from app.core.agents.data_analyst.state import ToolResult

    return ToolResult(
        step_id=step_id, tool="sql_query", status="SUCCESS",
        input={"sql": "SELECT 日期, 营收 FROM t"},
        output={"rows": rows, "row_count": len(rows)},
    )


def _state(session_id: str, *results):
    from app.core.agents.data_analyst.state import AgentState

    st = AgentState(session_id=session_id, user_query="营收分析")
    st.tool_results = list(results)
    st.status = "FINISH"
    return st


SALES_ROWS = [
    {"日期": "2026-01", "营收": 120},
    {"日期": "2026-02", "营收": 150},
    {"日期": "2026-03", "营收": 180},
]


def test_auto_charts_generates_from_real_evidence(env):
    """有数值证据行时自动补图，产出与 collect_charts 同构的图字典。"""
    from app.core.agents.data_analyst.report_viz import auto_charts

    st = _state("s1", _sql_step("step1", SALES_ROWS))
    charts = auto_charts(st, max_charts=2)
    assert charts, "有数值证据时应至少补出 1 张图"
    c = charts[0]
    assert c["name"].endswith(".png")
    # x/y 是**数据键**，必须与 data 行键一致（历史 bug：曾被覆写成业务列名，
    # 前端按 x/y 取值全 undefined → 空白图）。业务列名放 display，不进 x/y。
    assert c["chart_spec"]["x"] == "label" and c["chart_spec"]["y"] == "value"
    assert c["chart_spec"]["display"] == {"x": "日期", "y": "营收"}
    assert c["title"] == "营收（按日期）"
    assert len(c["chart_spec"]["data"]) == 3
    assert set(c["chart_spec"]["data"][0]) == {"label", "value"}
    # 文件真的落在会话目录、且是合法字节
    p = env / c["name"]
    assert p.is_file() and p.read_bytes()[:8] == PNG_BYTES[:8]


def test_auto_charts_skips_when_no_numeric(env):
    """全是非数值列时凑不出图，返回空（不是错误）。"""
    from app.core.agents.data_analyst.report_viz import auto_charts

    rows = [{"姓名": "甲"}, {"姓名": "乙"}]
    st = _state("s2", _sql_step("step1", rows))
    assert auto_charts(st, max_charts=2) == []


EN_ROWS = [
    {"region_name": "华东", "total_rev": 120},
    {"region_name": "华北", "total_rev": 150},
    {"region_name": "华南", "total_rev": 180},
]


def test_auto_charts_uses_chinese_labels_not_field_names(env):
    """业务读者看到的是中文名，不应漏出 value/label/英文列名。

    历史缺陷——自动配图用 label/value 通用键传数据，matplotlib 轴名与
    ECharts 轴名/图例直接显示 "value"，标题写成 "total_rev（按region_name）"。
    """
    from app.core.agents.data_analyst.report_viz import auto_charts, _zh_column

    assert _zh_column("region_name") == "区域"
    assert _zh_column("total_rev") == "销售额"
    assert _zh_column("customer_count") == "客户数"
    assert _zh_column("order_total") == "订单量"

    st = _state("szh", _sql_step("step1", EN_ROWS))
    c = auto_charts(st, max_charts=1)[0]
    assert c["title"] == "销售额（按区域）"
    assert c["chart_spec"]["display"] == {"x": "区域", "y": "销售额"}

    opt = c["chart_spec"]["echarts_option"]
    assert opt["xAxis"]["name"] == "区域"
    assert opt["yAxis"]["name"] == "销售额"
    assert opt["series"][0]["name"] == "销售额"
    rc = c["chart_spec"]["recharts"]
    assert rc["xLabel"] == "区域" and rc["yLabel"] == "销售额"
    # 数据键仍是 label/value（自洽，不展示给用户）；所有**展示位**都是中文名
    shown = [c["title"], opt["xAxis"]["name"], opt["yAxis"]["name"],
             opt["series"][0]["name"], rc["xLabel"], rc["yLabel"],
             *c["chart_spec"]["display"].values()]
    for text in shown:
        assert "value" not in text and "label" not in text, text
        assert "total_rev" not in text and "region_name" not in text, text


def test_auto_charts_respects_max(env):
    from app.core.agents.data_analyst.report_viz import auto_charts

    st = _state("s3", _sql_step("step1", SALES_ROWS),
                _sql_step("step2", [{"地区": "华东", "成本": 30},
                                    {"地区": "华北", "成本": 40}]))
    charts = auto_charts(st, max_charts=1)
    assert len(charts) == 1


def test_viz_tool_emits_chart_spec(env):
    """VIZ/03：viz_tool 在静态 PNG 之外产出结构化 chart_spec。"""
    from app.core.tools import viz_tool

    if not viz_tool._HAVE_MPL:  # pragma: no cover
        pytest.skip("本机未安装 matplotlib")
    out = viz_tool.run({"data": [{"d": "1月", "v": 10}, {"d": "2月", "v": 20}],
                        "x": "d", "y": "v", "chart_type": "line",
                        "title": "营收趋势"}, workdir=str(env))
    assert out["ok"] and out["chart_spec"]["type"] == "line"
    assert out["chart_spec"]["data"][1]["v"] == 20


def test_viz_tool_spec_has_dual_renderers(env):
    """VIZ/04：chart_spec 同时预编译 echarts_option 与 recharts，前端零拼装。"""
    from app.core.tools import viz_tool

    if not viz_tool._HAVE_MPL:  # pragma: no cover
        pytest.skip("本机未安装 matplotlib")
    for chart_type in ("bar", "line", "pie"):
        out = viz_tool.run({"data": [{"d": "华东", "v": 10}, {"d": "华北", "v": 20}],
                            "x": "d", "y": "v", "chart_type": chart_type,
                            "title": "占比"}, workdir=str(env))
        spec = out["chart_spec"]
        # 通用形状保留（向后兼容旧前端）
        assert spec["type"] == chart_type
        assert spec["x"] == "d" and spec["y"] == "v"
        # ECharts option：有 tooltip + series；非 pie 有 category xAxis
        opt = spec["echarts_option"]
        assert opt["tooltip"]["trigger"] == ("item" if chart_type == "pie" else "axis")
        assert opt["series"] and opt["series"][0]["type"] == chart_type
        if chart_type != "pie":
            assert opt["xAxis"]["type"] == "category"
            assert opt["xAxis"]["data"] == ["华东", "华北"]
        else:
            assert opt["series"][0]["data"] == [{"name": "华东", "value": 10},
                                                {"name": "华北", "value": 20}]
        # Recharts shape：组件直接吃
        rc = spec["recharts"]
        assert rc["type"] == chart_type
        assert rc["xKey"] == "d" and rc["yKeys"] == ["v"]
        assert rc["data"] == spec["data"]


def test_auto_charts_spec_carries_dual_renderers(env):
    """VIZ/04：auto_charts 直接复用 viz_run 的 spec，不自己拼一份。"""
    from app.core.agents.data_analyst.report_viz import auto_charts

    st = _state("sviz04", _sql_step("step1", SALES_ROWS))
    charts = auto_charts(st, max_charts=1)
    assert charts and charts[0]["chart_spec"]
    spec = charts[0]["chart_spec"]
    assert "echarts_option" in spec and "recharts" in spec
    assert spec["recharts"]["data"] == spec["data"]


def test_auto_charts_spec_keys_are_self_consistent(env):
    """回归：spec 的 x/y 与预编译渲染块必须都指向 data 的真实行键。

    历史缺陷——auto_charts 把 x/y 覆写成业务列名（month/营收），而 data 行键
    仍是 {label,value}，前端 RechartsView 按 x/y 取值全 undefined → 图空白只剩图例。
    钉死"任一渲染器读到的 key 都在 data 行里真实存在"这一不变量。
    """
    from app.core.agents.data_analyst.report_viz import auto_charts

    st = _state("skeys", _sql_step("step1", SALES_ROWS))
    charts = auto_charts(st, max_charts=1)
    spec = charts[0]["chart_spec"]
    row = spec["data"][0]
    rc = spec["recharts"]
    # 通用形状的 x/y、recharts 的 xKey/yKeys 全部落在真实行键内
    assert spec["x"] in row and spec["y"] in row
    assert rc["xKey"] in row
    assert all(k in row for k in rc["yKeys"])
    # ECharts 的 series 数据已按 category 直出（非列名寻址），不依赖 x/y
    assert spec["echarts_option"]["series"][0]["data"]


def test_report_viz_endpoint(env, monkeypatch):
    """VIZ/02：/analyze/report/viz 返回结构化仪表板 JSON。"""
    from fastapi.testclient import TestClient

    from app.core.agents.data_analyst import checkpoint
    from app.core.agents.data_analyst.charts import embed_charts
    from app.core.agents.data_analyst.report_viz import auto_charts
    from app.core.security import auth as auth_mod
    from app.main import app

    st = _state("sviz", _sql_step("step1", SALES_ROWS))
    charts = auto_charts(st, max_charts=2)
    st.report = embed_charts("## 结论\n营收逐月上升。", charts, "sviz")
    checkpoint.save(st)

    monkeypatch.setattr(auth_mod, "enabled", lambda: False)
    client = TestClient(app)
    resp = client.get("/api/v1/chat/analyze/report/viz/sviz")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) >= {"metrics", "charts", "table", "summary"}
    assert body["table"]["columns"] == ["日期", "营收"]
    assert len(body["table"]["rows"]) == 3
    assert "结论" in body["summary"]
    assert body["charts"], "强制配图后端点应带回至少一张图"
    ch = body["charts"][0]
    assert ch["url"].startswith("/api/v1/chat/analyze/chart/sviz/")
    # x/y = 数据键（与 data 行键一致）；业务列名在 display
    assert ch["chart_spec"]["y"] == "value"
    assert ch["chart_spec"]["display"] == {"x": "日期", "y": "营收"}


def test_report_viz_404_when_no_run(env, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.security import auth as auth_mod
    from app.main import app

    monkeypatch.setattr(auth_mod, "enabled", lambda: False)
    client = TestClient(app)
    resp = client.get("/api/v1/chat/analyze/report/viz/nope")
    assert resp.status_code == 404


def test_auto_charts_off_does_not_break_reporter(env, monkeypatch):
    """开关关闭时报告照常交付（不补图），不抛异常。"""
    from app.core.agents.data_analyst import nodes

    monkeypatch.setenv("AUTO_REPORT_CHARTS_ENABLED", "false")
    get_settings.cache_clear()
    st = _state("s4", _sql_step("step1", SALES_ROWS))
    st.analysis.__dict__["metrics"] = []
    out = nodes.run_reporter(st)
    assert isinstance(out.report, str) and out.report
    get_settings.cache_clear()
