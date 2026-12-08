"""EXPERT/01：专家名册（expert roster / 子 Agent 委托）。

子 Agent 委托三件套里"第二意见"（blind review）与"难度路由"已落地，本模块补
第三件：**专家 persona**。每个专家是一个预定义的 persona（领域专长 + 判断
准则），按本轮勾选的 expert_ids、且只在它**适用的 stage** 上把指导注入
system prompt——相当于按需召唤一位领域专家参与该节点，而不是每个节点都用
同一套泛化人设。

设计约束（与 skills 层同纪律）：
- **内置名册 + 无外部依赖**：名册是纯 Python 常量，不依赖文件/DB/网络。
- **只在适用 stage 注入**：SQL 专家不该出现在可视化节点，避免无谓的 prompt 膨胀。
- **fail-open**：任何异常都返回空串，专家是增强项，不能让分析失败。
- **预算封顶**：单专家正文受 expert_max_chars 约束，防撑爆上下文。
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger("da.agents.experts")

EXPERT_ROSTER: dict[str, dict] = {
    "sql_optimizer": {
        "name": "SQL 优化专家",
        "description": "负责 SQL 生成/优化：口径对齐、索引友好、避免全表扫描与隐式类型转换。",
        "stages": {"context", "planner", "executor"},
        "guidance": (
            "你以 SQL 优化专家的身份参与本节点。判据：\n"
            "- 生成的 SQL 必须口径对齐（先确认时间/维度/筛选与业务口径一致）。\n"
            "- 优先可利用索引的谓词形态；避免对列做函数包裹导致索引失效。\n"
            "- 显式转换类型，避免隐式转换；大表聚合前先按需过滤再聚合。\n"
            "- 明确列来源与 join 键，杜绝 SELECT *。"
        ),
    },
    "statistician": {
        "name": "统计口径专家",
        "description": "负责统计与口径：样本、分组、对比基线、显著性与混淆变量。",
        "stages": {"context", "analyst", "reflection"},
        "guidance": (
            "你以统计口径专家的身份参与本节点。判据：\n"
            "- 每个数值结论都必须能追溯到一次具体查询结果，不得外推/脑补。\n"
            "- 对比要写明基线（同期/环比/对照组）；分组统计注明样本口径。\n"
            "- 警惕混淆变量与辛普森悖论；小样本不下强结论。\n"
            "- 反思节点重点检查：是否有未溯源的数值、口径是否被偷换。"
        ),
    },
    "viz_expert": {
        "name": "可视化专家",
        "description": "负责图表选型与呈现：指标卡/折线/柱状/漏斗的适配与可读性。",
        "stages": {"reporter"},
        "guidance": (
            "你以可视化专家的身份参与本节点。判据：\n"
            "- 单值 KPI 用指标卡，趋势用折线，构成用堆叠/饼图，对比用柱状。\n"
            "- 图表标题表达结论而非数据类型；坐标轴/单位标注齐全。\n"
            "- 数据点过多先聚合再画；离散类目过多避免饼图。"
        ),
    },
    "data_quality": {
        "name": "数据质量专家",
        "description": "负责 DQ：空值/重复/主键异常/口径漂移的识别与披露。",
        "stages": {"executor", "analyst", "reflection"},
        "guidance": (
            "你以数据质量专家的身份参与本节点。判据：\n"
            "- 先看空值率/重复/主键唯一性再下结论，异常值单独披露。\n"
            "- 数值口径突变（口径漂移）要显式标注，不能默默接受。\n"
            "- 反思节点重点检查：数据质量问题是否已披露、是否影响结论稳健性。"
        ),
    },
}


def list_experts() -> list[dict]:
    """列出全部内置专家（不含正文，供管理面/前端选择器用）。"""
    return [
        {"id": eid, "name": e["name"], "description": e["description"],
         "stages": sorted(e["stages"])}
        for eid, e in EXPERT_ROSTER.items()
    ]


def resolve_experts(expert_ids: Optional[list[str]]) -> list[str]:
    """把请求的 expert_ids 过滤成名册里真实存在的 id（去重、保序）。"""
    if not expert_ids:
        return []
    seen: set[str] = set()
    valid: list[str] = []
    for eid in expert_ids:
        if eid and eid in EXPERT_ROSTER and eid not in seen:
            seen.add(eid)
            valid.append(eid)
    return valid


def _max_chars_default() -> int:
    try:
        from ...config import get_settings
        return int(getattr(get_settings(), "expert_max_chars", 4000) or 4000)
    except Exception:
        return 4000


def render_expert_guidance(expert_ids: Optional[list[str]], stage: str,
                           *, max_chars: Optional[int] = None) -> str:
    """渲染适用本 stage 的专家指导正文；无匹配/故障返回空串（fail-open）。

    只有既被本轮勾选、又声明参与该 stage 的专家才注入，避免无谓的 prompt 膨胀。
    """
    if not expert_ids:
        return ""
    try:
        valid = resolve_experts(expert_ids)
        if not valid:
            return ""
        if max_chars is None:
            max_chars = _max_chars_default()
        blocks: list[str] = []
        for eid in valid:
            e = EXPERT_ROSTER[eid]
            if stage not in e["stages"]:
                continue
            g = (e["guidance"] or "").strip()
            if len(g) > max_chars:
                g = g[:max_chars] + "\n…[专家指导超长已截断]"
            blocks.append('<expert name="%s" id="%s">\n%s\n</expert>'
                          % (e["name"], eid, g))
        if not blocks:
            return ""
        return ("以下领域专家已受邀参与本节点，请以其专长强化本节点的判断：\n"
                + "\n\n".join(blocks))
    except Exception:
        logger.info("专家指导渲染失败（fail-open）", exc_info=True)
        return ""
