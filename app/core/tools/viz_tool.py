"""``visualization`` tool – render a chart from a data spec and persist a PNG."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

try:  # matplotlib is optional at import time; degrade gracefully
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.font_manager as _fm
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter
    _HAVE_MPL = True
except Exception:  # pragma: no cover
    _HAVE_MPL = False


#: 中文字体候选（按优先级）。matplotlib 默认 sans-serif 首位是 DejaVu Sans，
#: **不含 CJK 字形**——中文标题会被画成一排空心方块（tofu）。
#: 2026-09-15 真模型跑 `test_visualization_runs` 时暴露：报告图内嵌（D51）刚上线，
#: 但中文标题的图实际是废图（`Glyph ... missing from font(s) DejaVu Sans`）。
_CJK_FONT_CANDIDATES = (
    "Microsoft YaHei",      # Windows
    "SimHei",               # Windows 备选
    "PingFang SC",          # macOS
    "Heiti SC",             # macOS 备选
    "Noto Sans CJK SC",     # Linux
    "Source Han Sans SC",   # Linux 思源
    "WenQuanYi Zen Hei",    # Linux 文泉驿
)


def _configure_cjk_font() -> str | None:
    """把本机**实际可用**的 CJK 字体插到 sans-serif 最前，返回选中的字体名。

    没有任何 CJK 字体时返回 None 并**保持原样**——不能因为选不到字体就让
    画图整个失败（ASCII 标题仍然是对的，坏一半好过全坏）。
    `axes.unicode_minus=False`：负号在无 CJK 字体时也会变方块。
    """
    if not _HAVE_MPL:  # pragma: no cover
        return None
    available = {f.name for f in _fm.fontManager.ttflist}
    chosen = next((n for n in _CJK_FONT_CANDIDATES if n in available), None)
    if chosen is None:  # pragma: no cover - 本机与 CI 均有中文字体
        return None
    # 插到最前而不是覆盖：DejaVu Sans 仍是 ASCII/数学符号的兜底
    matplotlib.rcParams["font.sans-serif"] = [chosen, *matplotlib.rcParams["font.sans-serif"]]
    matplotlib.rcParams["axes.unicode_minus"] = False
    return chosen


_CJK_FONT = _configure_cjk_font() if _HAVE_MPL else None


# Windows 保留字符 + 控制字符（macOS/Linux 也一并挡掉，产物要能跨平台搬运）
_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
#: 空白（含全角空格）→ `_`：读侧白名单不含空白，留着会让图在端点里静默 400
_WHITESPACE = re.compile(r"\s+|　")
_MAX_NAME_LEN = 80

# Windows 设备名：`con.png` 这类名字连文件都建不出来（savefig 会莫名失败）
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


def safe_chart_name(title: Any) -> str:
    """把 LLM 给的 ``title`` 变成安全文件名（**写侧**消毒）。

    `title` 来自 planner 参数或 ``ctx.objective[:30]``，即**任意串**。
    D51 之前直接 ``wd / f"{title}.png"``——title 含 ``../`` 时图会被写到会话目录
    **之外**；读侧白名单再严也堵不住写侧。规则：

    1. 只取最后一段路径（``a/b/c`` → ``c``，同时归一 Windows 的 ``\\``）；
    2. 替换非法字符、把空白折成 ``_``（读侧白名单不含空白）；
    3. 剥掉首尾空白与点（``..`` / ``.`` 这类"等于没起名"的值）；
    4. Windows 设备名前面加 ``_``（``con`` → ``_con``）；
    5. 空 → ``chart``（确定的兜底名，不留随机性）。

    产物必须能通过**读侧**白名单（`charts.is_safe_chart_name`）——
    否则图会静默消失，见 `test_sanitized_names_always_pass_the_read_side_whitelist`。
    """
    raw = str(title or "").replace("\\", "/").split("/")[-1]
    cleaned = _INVALID_NAME_CHARS.sub("_", raw)
    cleaned = _WHITESPACE.sub("_", cleaned).strip().strip(".").strip()
    cleaned = cleaned[:_MAX_NAME_LEN]
    if cleaned.lower() in _RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned or "chart"



def run(params: dict[str, Any], workdir: str | None = None,
        name_override: str | None = None) -> dict[str, Any]:
    if not _HAVE_MPL:
        return {"ok": False, "error": "matplotlib 未安装，无法生成图表"}
    data = params.get("data") or []
    csv_path = params.get("csv_path")
    if csv_path and not data:
        import pandas as pd
        data = pd.read_csv(csv_path).to_dict(orient="records")
    if not data:
        return {"ok": False, "error": "缺少 data 或 csv_path"}
    x = params.get("x")
    y = params.get("y")
    chart_type = (params.get("chart_type") or "bar").lower()
    title = params.get("title", "chart")
    # 轴/图例展示名：自动配图用 label/value 通用键传数据，但读者看到应是业务中文名
    # （"销售额"而非 "value"）。缺省时回退到数据键本身。
    axis_labels = params.get("axis_labels") or {}
    x_label = str(axis_labels.get("x") or x or "")
    y_label = str(axis_labels.get("y") or y or "")

    try:
        xs = [r.get(x) for r in data]
        ys = [r.get(y) for r in data]
        fig, ax = plt.subplots(figsize=(8, 4.5))
        if chart_type == "line":
            ax.plot(xs, ys, marker="o", label=y_label or None)
        elif chart_type == "pie":
            ax.pie(ys, labels=xs, autopct="%1.1f%%")
        else:
            ax.bar([str(v) for v in xs], ys, label=y_label or None)
        ax.set_title(title)
        ax.set_xlabel(x_label)
        ax.set_ylabel(y_label)
        _format_large_y_axis(ax, ys)
        if chart_type in ("line", "bar") and y_label:
            ax.legend()
        fig.tight_layout()
        wd = Path(workdir or tempfile.mkdtemp(prefix="da_viz_"))
        wd.mkdir(parents=True, exist_ok=True)
        # D51：文件名必须消毒——`title` 是 LLM 给的任意串，不消毒会写出会话目录。
        # name_override：调用方（如 report_viz）已按读侧白名单备好文件名时精确采用
        # （可能带 .png），避免写侧按 title 派生名（保留全角括号等）落盘后
        # 过不了读侧白名单被静默丢弃。
        if name_override:
            stem = name_override[:-len(".png")] if name_override.lower().endswith(".png") \
                else name_override
        else:
            stem = safe_chart_name(title)
        out_path = wd / f"{stem}.png"
        fig.savefig(out_path, dpi=120)
        plt.close(fig)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    # VIZ/03：除静态 PNG 外再产一份结构化 spec（类型+数据），前端可用 ECharts/Recharts
    # 渲染交互图（hover/缩放）；后端保持 renderer-agnostic，只管发 spec。x/y 用原始列名，
    # 无列名（自动配图传 label/value）时回退到 x/y 参数本身。
    x_key = x or "label"
    y_key = y or "value"
    spec = {
        "type": chart_type,
        "title": title,
        "x": x_key,
        "y": y_key,
        "data": data,
    }
    # VIZ/04：把同一份数据预编译成两种前端渲染器的原生形状——前端按自身技术栈
    # 直接取对应字段渲染交互图（tooltip/hover/缩放），无需再自行拼 option。
    # ECharts 用显式 option（category 轴 + tooltip + legend）；Recharts 给
    # {type, data, xKey, yKeys[]}，组件直接吃。data 保持原始行字典，两种渲染器共享。
    try:
        xs_v = [r.get(x_key) if isinstance(r, dict) else r for r in data]
        ys_v = [r.get(y_key) if isinstance(r, dict) else r for r in data]
        spec["echarts_option"] = _build_echarts_option(chart_type, title, xs_v, ys_v,
                                                       x_key, y_key,
                                                       x_label=x_label, y_label=y_label)
        spec["recharts"] = {"type": chart_type, "data": data,
                            "xKey": x_key, "yKeys": [y_key],
                            "xLabel": x_label, "yLabel": y_label}
    except Exception:  # 预编译失败不阻塞主链路，前端仍可用 type/x/y/data 兜底
        pass
    return {"ok": True, "image_path": str(out_path), "chart_type": chart_type,
            "points": len(data), "chart_spec": spec}


def _format_large_y_axis(ax: Any, ys: list[Any]) -> None:
    """百万量级数值默认走科学计数法(1e6)，业务读者难读；改千分位显示。"""
    try:
        finite = [float(v) for v in ys if isinstance(v, (int, float)) and not isinstance(v, bool)]
    except (TypeError, ValueError):
        return
    if not finite or max(abs(v) for v in finite) < 1e5:
        return
    try:
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _pos: f"{v:,.0f}"))
    except Exception:  # pragma: no cover - 格式化失败不影响出图
        return


def _build_echarts_option(chart_type: str, title: str, xs: list[Any], ys: list[Any],
                          x_key: str, y_key: str,
                          x_label: str = "", y_label: str = "") -> dict[str, Any]:
    """把 {type,xs,ys} 编成 ECharts option。pie 用 name/value 对，其余用 category 轴。"""
    x_name = x_label or x_key
    y_name = y_label or y_key
    base: dict[str, Any] = {
        "title": {"text": title},
        "tooltip": {"trigger": "item" if chart_type == "pie" else "axis"},
    }
    if chart_type == "pie":
        pairs = [{"name": str(a), "value": b} for a, b in zip(xs, ys)]
        base["series"] = [{"type": "pie", "name": title or y_name, "data": pairs}]
        return base
    base["xAxis"] = {"type": "category", "name": x_name, "data": [str(a) for a in xs]}
    base["yAxis"] = {"type": "value", "name": y_name}
    base["legend"] = {}
    series_type = "line" if chart_type == "line" else "bar"
    base["series"] = [{"type": series_type, "name": y_name, "data": list(ys)}]
    return base
