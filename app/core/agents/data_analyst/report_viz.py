"""VIZ/01：报告强制配图 —— Reporter 定稿后，基于**真实查询结果行**自动补图。

断在哪：图能否出现在报告里，此前完全取决于 Planner 有没有调度 `visualization`
工具。Planner 一旦不调，`collect_charts` 采集到的就是空——于是"偶尔有图"。
本模块把配图从 Planner 的意愿里解耦：报告定稿后直接读 `_report_evidence`
（SQL / profile 的**真实返回行**），挑出「类别列 × 数值列」生成 1-2 张图，
产出与 `charts.collect_charts` **同构**的图字典，喂给同一个 `embed_charts`。

三条纪律：
- **只画真数据**：数据源是证据行，不是模型编的数字（与 E1 溯源同一口径）。
- **文件名消毒**：写侧走 `viz_tool.safe_chart_name`，且必须能过读侧
  `charts.is_safe_chart_name`；过不去的名字直接跳过（宁缺毋滥，不写裂图）。
- **fail-open**：任何异常都不打断报告交付——配图是增益，不是依赖。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("da.report_viz")

# 数值列候选名的中文/英文关键词：用于在无类型信息时猜"哪列更像度量"。
_MEASURE_HINTS = ("额", "量", "数", "率", "比", "价", "计", "sum", "count",
                  "total", "amount", "revenue", "qty", "num", "avg", "rate")
# 类别列候选关键词：时间/地区/名称之类适合做 x 轴。
_DIMENSION_HINTS = ("日期", "时间", "月", "日", "年", "地区", "区域", "城市",
                    "类别", "分类", "品", "名", "部门", "渠道", "date", "month",
                    "day", "year", "region", "city", "category", "name", "type")

# 列名 → 业务中文展示名。业务读者看到的坐标轴/图例应是"销售额"而非 "value" 或
# "total_rev"。按**子串**匹配（英文小写），首个命中即用；无命中回退原名。
_COLUMN_ZH: tuple[tuple[str, str], ...] = (
    ("region", "区域"),
    ("province", "省份"),
    ("city", "城市"),
    ("country", "国家"),
    ("product_name", "产品"),
    ("product", "产品"),
    ("category", "品类"),
    ("channel", "渠道"),
    ("department", "部门"),
    ("store", "门店"),
    ("customer", "客户数"),
    ("order", "订单量"),
    ("quantity", "数量"),
    ("qty", "数量"),
    # 度量名词放 "total/amount" 之前：total_rev 应先判成销售额而非"合计"
    ("revenue", "销售额"),
    ("rev", "销售额"),
    ("sales", "销售额"),
    ("turnover", "销售额"),
    ("gmv", "销售额"),
    ("amount", "金额"),
    ("profit", "利润"),
    ("cost", "成本"),
    ("price", "价格"),
    ("avg", "均值"),
    ("rate", "比率"),
    ("ratio", "占比"),
    ("count", "数量"),
    ("num", "数量"),
    ("total", "合计"),
    ("date", "日期"),
    ("month", "月份"),
    ("year", "年份"),
    ("day", "日期"),
    ("period", "周期"),
    ("label", "分类"),
    ("id", "编号"),
)

#: 时间类缩写列名。缩写只有 2-3 个字母，按**整列名/token 精确**匹配，
#: 不能走子串——否则 ``dt`` 会误伤 ``width``、``ym`` 会误伤 ``symmetry``。
_TIME_ABBR: dict[str, str] = {
    "ym": "年月", "yearmonth": "年月", "year_month": "年月",
    "yyyymm": "年月", "yyyymmdd": "日期",
    "dt": "日期", "ts": "时间", "datetime": "日期", "timestamp": "时间",
    "mon": "月份", "mth": "月份",
    "yr": "年份",
    "wk": "周", "week": "周", "weekday": "星期",
    "quarter": "季度", "qtr": "季度",
}


def _zh_column(name: Any) -> str:
    """把数据库列名翻成业务可读的中文展示名（无命中回退原名）。"""
    raw = str(name or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if low in _TIME_ABBR:
        return _TIME_ABBR[low]
    # 带前缀的缩写列（sale_ym / order_dt）：按 token 边界找，不碰子串
    for tok in re.split(r"[^a-z0-9]+", low):
        if tok in _TIME_ABBR:
            return _TIME_ABBR[tok]
    for key, zh in _COLUMN_ZH:
        if key in low:
            return zh
    return raw


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return False
        try:
            float(text)
            return True
        except ValueError:
            return False
    return False


def _as_float(value: Any) -> float | None:
    if not _is_number(value):
        return None
    try:
        return float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def _column_score(name: str, hints: tuple[str, ...]) -> int:
    """列名命中关键词数（大小写不敏感）。用于在多候选里挑更"像"的那列。"""
    low = str(name or "").lower()
    return sum(1 for h in hints if h in low)


def _classify_columns(columns: list[str], rows: list[dict[str, Any]]
                      ) -> tuple[list[str], list[str]]:
    """把列分成 (维度列, 度量列)。度量列按"多数行是数值"判定。"""
    dims: list[str] = []
    measures: list[str] = []
    for col in columns:
        vals = [r.get(col) for r in rows]
        non_empty = [v for v in vals if v is not None and str(v).strip() != ""]
        if not non_empty:
            continue
        numeric = sum(1 for v in non_empty if _is_number(v))
        if numeric >= max(1, int(len(non_empty) * 0.8)):
            measures.append(col)
        else:
            dims.append(col)
    return dims, measures


def _pick_axes(dims: list[str], measures: list[str]
               ) -> tuple[str | None, str | None]:
    """选一对 (x=维度, y=度量)。各自按关键词评分排序；没有维度列时退化为序号。"""
    dim = None
    if dims:
        dim = max(dims, key=lambda c: _column_score(c, _DIMENSION_HINTS))
    measure = None
    if measures:
        measure = max(measures, key=lambda c: _column_score(c, _MEASURE_HINTS))
    return dim, measure


def _chart_data(rows: list[dict[str, Any]], x: str | None, y: str
                ) -> list[dict[str, Any]]:
    """按 (x, y) 组装 viz_tool 的 data；x 缺列时用行序号补一个"序号"维度。"""
    data: list[dict[str, Any]] = []
    for i, r in enumerate(rows):
        yv = _as_float(r.get(y))
        if yv is None:
            continue
        if x is not None:
            xv = r.get(x)
            if xv is None or str(xv).strip() == "":
                continue
            label = str(xv)
        else:
            label = str(i + 1)
        data.append({"label": label, "value": yv})
    return data


def _too_repetitive(labels: list[str], min_points: int = 6,
                    max_unique_ratio: float = 0.5) -> bool:
    """x 轴标签是否重复度过高（如 60 行同一组区域反复出现）。

    这类图既不可读又和首图撞名。小样本（< min_points）不判定——两三个点的
    分类图是正常的。唯一标签占比低于 ``max_unique_ratio`` 视为重复。
    """
    if len(labels) < min_points:
        return False
    return len(set(labels)) / len(labels) < max_unique_ratio


def _safe_name(title: str, used: set[str]) -> tuple[str, str]:
    """(标题, 文件名)。文件名必须能过**读侧**白名单——否则 viz_tool 写出的图
    会被 collect_charts 静默丢弃（全角括号等字符不在白名单内）。

    消毒后仍不在白名单内则退回中性名 ``报告图``/``报告图_2``；同名去重。
    """
    from ....core.tools.viz_tool import safe_chart_name
    from .charts import is_safe_chart_name

    base = safe_chart_name(title)
    candidate = f"{base}.png"
    if not is_safe_chart_name(candidate):
        candidate = "报告图.png"
    name = candidate
    n = 2
    while name in used:
        stem = candidate[:-len(".png")]
        name = f"{stem}_{n}.png"
        n += 1
    return title, name


def auto_charts(state: Any, max_charts: int = 2) -> list[dict[str, Any]]:
    """从证据行生成 1-2 张图，返回与 ``charts.collect_charts`` 同构的图字典。

    返回空列表表示"本轮没凑出可画的图"（无有效数值列 / 生成失败），**不是错误**。
    """
    if state is None or max_charts <= 0:
        return []
    try:
        from ....core.tools import session_workdir
        from ....core.tools.viz_tool import run as viz_run
        from .charts import is_safe_chart_name
        from .nodes import _report_evidence
    except Exception:  # pragma: no cover - 导入环境异常
        return []

    try:
        workdir = Path(session_workdir(getattr(state, "session_id", "") or "")).resolve()
    except Exception:
        return []

    charts: list[dict[str, Any]] = []
    used: set[str] = set()
    used_titles: set[str] = set()
    for ev in _report_evidence(state, max_rows=60):
        if len(charts) >= max_charts:
            break
        rows = ev.get("rows") or []
        columns = ev.get("columns") or []
        if not rows or not columns:
            continue
        dims, measures = _classify_columns(list(columns), rows)
        if not measures:
            continue  # 全是非数值列，画不出来
        x, y = _pick_axes(dims, measures)
        data = _chart_data(rows, x, y)
        if len(data) < 2:
            continue  # 单点不成图
        # 第二张常是「按区域」的重复明细（60 行、同一组区域反复出现）：
        # 既与首图同名、又不可读。同名去重 + x 标签重复度过高时跳过。
        if x is not None and _too_repetitive([d["label"] for d in data]):
            continue
        _time_like = _column_score(x or "", ("日期", "时间", "月", "日", "年",
                                             "date", "month", "day", "year"))
        chart_type = "line" if (x and _time_like) else "bar"
        dim_label = _zh_column(x) or "序号"
        measure_label = _zh_column(y)
        title = f"{measure_label}（按{dim_label}）" if measure_label else f"按{dim_label}"
        if title in used_titles:
            continue  # 与已生成的图同名——业务读者分不清，跳过
        _, name = _safe_name(title, used)
        if not is_safe_chart_name(name):
            continue
        try:
            result = viz_run({"data": data, "x": "label", "y": "value",
                              "chart_type": chart_type, "title": title,
                              "axis_labels": {"x": dim_label, "y": measure_label}},
                             workdir=str(workdir), name_override=name)
        except Exception as exc:  # viz 故障不打断报告
            logger.warning("自动配图生成失败（fail-open）：%s", exc)
            continue
        if not (result or {}).get("ok"):
            continue
        out_path = result.get("image_path")
        try:
            resolved = Path(str(out_path)).resolve()
            resolved.relative_to(workdir)  # 越界一律不认
        except Exception:
            continue
        if not resolved.is_file() or resolved.name != name:
            continue
        used.add(name)
        used_titles.add(title)
        # VIZ/04：直接复用 viz_run 返回的 chart_spec——它已含 type/x/y/data 通用形状
        # 加预编译的 echarts_option/recharts，避免这里再拼一份和工具侧不一致。
        spec = dict(result.get("chart_spec") or {
            "type": chart_type, "title": title,
            "x": "label", "y": "value", "data": data,
        })
        # 自动配图传给 viz_run 的是 label/value 通用键，data 行键、预编译的
        # echarts_option/recharts 都按 label/value 建的。**x/y 是数据键**，必须与
        # 行键一致，否则前端按 x/y 取值会全读到 undefined → 空白图（真模型跑
        # "月度趋势+预测"时暴露）。业务列名（营收/日期）不写进 x/y，改放 display
        # ——它只给读者/上游看，绝不被渲染器当 key 用。业务语义仍在 title 里。
        spec["display"] = {"x": dim_label, "y": measure_label or y}
        charts.append({
            "name": name,
            "title": title,
            "chart_type": result.get("chart_type") or chart_type,
            "step_id": ev.get("step", ""),
            "path": str(resolved),
            "chart_spec": spec,
        })
    return charts
