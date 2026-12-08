"""TOOL/01：工具渐进披露（Tool Drawer 模式）。

借鉴 dsh 生态 ``zyd232/dsh-tool-drawer``：常用工具放"桌面"（常驻），其余按需
从"抽屉"取（按任务关键词触发）。

断在哪：现有 ``core.tools.routing``（INTERVIEW/01 ③）是 **TF-IDF 相似度路由**——
工具数超过 ``tool_routing_threshold`` 才生效，且低于阈值就"回退全量"。本仓库当前
8 个 plannable 工具**未超阈值**，路由实际不生效，Planner 仍然拿到全量工具说明：
长 system prompt 既费 token，又让小模型在 ``sql_query`` / ``freeform`` 这类近义工具间
选择困难。Tool Drawer 用**规则触发**补的是另一维：核心工具无论查询长短都常驻，
只有确实需要某类能力（画图 / 假设检验）时才把对应工具摆上桌。

三条纪律（与本仓库其它接入一致）：
- **纯函数**：``open_drawer`` 只做「(query, tools) → tools'」，不碰 LLM、不做 I/O。
- **fail-open**：任何异常由调用方兜底回退全量，绝不让 Planner 无工具可用。
- **开关**：``tool_drawer_enabled=False``（默认关，保持与现状完全一致的行为）。

与现有路由的关系：**叠加不替换**。``select_tools_for_planner`` 先跑（工具多时收敛），
``open_drawer`` 在其结果上再收一层（按关键词触发）。两者都关闭/未触发时工具集不变。
MCP 外部工具**不参与** drawer 过滤（在 ``run_planner`` 中 drawer 先于 MCP 合并）。
"""
from __future__ import annotations

from typing import Iterable

# 常驻"桌面"的核心工具：无论查询怎么写都暴露给 Planner。
# 选它们是因为覆盖"理解 schema → 取数 → 提炼"的主干路径，缺任一环 Planner 就写不出可用计划。
CORE_TOOLS: frozenset[str] = frozenset({
    "schema_search",      # 找表/列（取数前必经）
    "knowledge_search",   # 业务口径（避免指标算错）
    "dataset_profile",    # 数据质量（join 放大 / 粒度）
    "sql_query",          # 主力取数
    "freeform",           # 复杂 SQL（多表/窗口）
})

# 条件"抽屉"工具：仅当查询命中本组任一关键词时才暴露。
# 结构：tool -> 触发关键词（子串匹配，小写比较）。纯函数、零依赖、离线可跑。
CONDITIONAL_TOOLS: dict[str, tuple[str, ...]] = {
    "visualization": (
        "图", "可视化", "画", "柱状", "折线", "趋势", "饼图", "散点",
        "chart", "plot", "visual",
    ),
    "python_analysis": (
        "检验", "显著性", "对比", "相关性", "回归", "建模", "清洗", "预测",
        "假设", "统计", "脚本", "python", "pandas",
    ),
}


def open_drawer(query: str, tools: Iterable[str]) -> list[str]:
    """按 Tool Drawer 规则过滤工具列表，返回过滤后的工具名（保序、去重）。

    规则：
    - ``CORE_TOOLS`` 常驻，只要出现在 ``tools`` 里就保留；
    - ``CONDITIONAL_TOOLS`` 里的工具，仅当 ``query`` 命中其关键词才保留；
    - 其余工具（如 ``image_analyze``）**不归 drawer 管**，原样保留——它们由
      其它结构化信号（如 ``uploaded_images``）决定是否注入，drawer 不越权过滤。

    ``query`` 为空时等价于"只保留常驻 + 非条件工具"（条件工具全收起）。
    纯函数：不抛异常、不做 I/O。
    """
    names = list(dict.fromkeys(t for t in tools if t))
    q = (query or "").lower()
    drawer_names = set(CONDITIONAL_TOOLS)
    out: list[str] = []
    for name in names:
        if name in CORE_TOOLS:
            out.append(name)  # 常驻
            continue
        if name in drawer_names:
            kws = CONDITIONAL_TOOLS.get(name, ())
            if any(kw.lower() in q for kw in kws):
                out.append(name)  # 命中关键词才上桌
            continue
        out.append(name)  # 非 drawer 工具：原样保留
    return out


def drawer_report(query: str, before: Iterable[str]) -> dict | None:
    """返回一次 drawer 过滤的观测信息（给 metadata），未收起任何工具时返回 None。

    便于线上排障：能看出"这次 drawer 收起了哪些工具、因为什么触发"。
    纯函数、fail-open（调用方 try/except）。
    """
    before_list = list(dict.fromkeys(t for t in before if t))
    after = open_drawer(query, before_list)
    collapsed = [t for t in before_list if t not in after]
    if not collapsed:
        return None
    triggered = {
        t: [kw for kw in CONDITIONAL_TOOLS.get(t, ())
            if kw.lower() in (query or "").lower()]
        for t in after
        if t in CONDITIONAL_TOOLS
    }
    return {"collapsed": collapsed, "kept": after, "triggered": triggered}
