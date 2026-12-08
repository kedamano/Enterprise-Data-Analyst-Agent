"""G10：渐进式披露 —— 只渲染**命中项**的详情，且预算不足时显式标注。

## 为什么

改造前：`skills_text` 把**用户勾选的全部技能正文**拼进提示词
（`skill_max_per_request=8` 封顶、`skill_max_chars=8000` 截断）。
问题是**未勾选 = 0 注入**，勾选 = 全量注入，中间没有「按任务相关性筛选」这一层。

改造后（本模块）：

1. 发现层常驻（`catalog.py`，名称/描述/标签，很便宜）
2. 按问题确定性匹配，取 Top-N
3. **只渲染命中项的详情**
4. 预算不足时**显式标注**（对齐项目「降级要可见」纪律，绝不静默截断）

## 预算策略（显式，不静默）

- 默认预算 `disclosure_budget_chars`（默认 6000 字符）
- 命中项按 score 降序逐个加入，直到预算耗尽
- 放不下的项：**保留名称占位**（让模型知道「还有这个能力可用」），并追加
  一行 `[还有 N 项未展开：xxx、yyy —— 预算不足]`
- 这样模型既知道全貌，也不会以为已经拿到全部细节
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from .catalog import CatalogHit, KIND_METHOD, KIND_SKILL, match_catalog

logger = logging.getLogger("da.disclosure")

DEFAULT_BUDGET_CHARS = 6000
TOP_N = 5


# --------------------------------------------------------------------------- #
# 详情加载（执行层）
# --------------------------------------------------------------------------- #
def _metric_detail(metric_id: str) -> str:
    try:
        from .semantic_registry import SemanticRegistry

        m = SemanticRegistry().get(metric_id)
        if not m:
            return ""
        lines = [
            f"### 指标模板：{m.display_name or m.metric}（{m.metric}）",
            f"- 说明：{m.description or '（无）'}",
            f"- SQL 模板：{m.sql_template or '（无）'}",
        ]
        if m.parameters:
            ps = "；".join(
                f"{p.name}({p.type}{'' if p.required else ',可选'}"
                f"{',默认=' + str(p.default) if p.default else ''})"
                for p in m.parameters
            )
            lines.append(f"- 参数：{ps}")
        if m.allowed_dimensions:
            lines.append(f"- 允许维度：{'、'.join(m.allowed_dimensions)}")
        if m.grain or m.unit or m.period_type:
            lines.append(f"- 粒度/单位/周期：{m.grain or '-'} / {m.unit or '-'} / {m.period_type or '-'}")
        if m.synonyms:
            lines.append(f"- 同义词：{'、'.join(m.synonyms[:8])}")
        return "\n".join(lines)
    except Exception:
        logger.info("指标详情加载失败: %s", metric_id, exc_info=True)
        return ""


def _skill_detail(skill_id: str) -> str:
    try:
        from ...skills import get_skill_store

        store = get_skill_store()
        item = store.get(skill_id, include_body=True)
        if not item:
            return ""
        name = item.get("name") or skill_id
        body = str(item.get("body") or "").strip()
        desc = str(item.get("description") or "")
        header = f"### 技能：{name}"
        if desc:
            header += f"\n- 用途：{desc}"
        return f"{header}\n{body}" if body else header
    except Exception:
        logger.info("技能详情加载失败: %s", skill_id, exc_info=True)
        return ""


def _method_detail(path: str) -> str:
    try:
        import pathlib

        p = pathlib.Path(path)
        if not p.is_file():
            return ""
        return f"### 方法：{p.stem}\n{p.read_text(encoding='utf-8', errors='replace')}"
    except Exception:
        logger.info("方法详情加载失败: %s", path, exc_info=True)
        return ""


def _detail_of(hit: CatalogHit) -> str:
    if hit.entry.kind == KIND_SKILL:
        return _skill_detail(hit.entry.detail_ref)
    if hit.entry.kind == KIND_METHOD:
        return _method_detail(hit.entry.detail_ref)
    return _metric_detail(hit.entry.detail_ref)


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def discover(query: str, *, kinds: Optional[list[str]] = None, top_n: int = TOP_N):
    """发现层：返回命中（供 planner / context 使用）。"""
    return match_catalog(query, top_n=top_n, kinds=kinds)


def render_for_prompt(discovery, budget_chars: int = DEFAULT_BUDGET_CHARS,
                      *, title: str = "语义与方法（按本轮问题命中）") -> str:
    """把命中项的**详情**渲染成提示词片段。

    预算策略：按 score 降序逐个加入；放不下的**保留名称占位 + 显式标注**，
    绝不静默截断。未命中项完全不占预算（它们不在 hits 里）。
    """
    hits = list(discovery.hits or [])
    if not hits:
        return ""

    lines: list[str] = [f"# {title}"]
    used = 0
    dropped: list[str] = []
    # 按名称去重：同名不同 id 的条目详情几乎一致，重复展开只浪费 prompt 预算
    rendered_names: set[str] = set()

    for hit in hits:
        nm = hit.entry.name
        if nm and nm in rendered_names:
            continue
        detail = _detail_of(hit)
        if not detail:
            continue
        if used + len(detail) + 2 <= budget_chars:
            lines.append(detail)
            used += len(detail) + 2
            if nm:
                rendered_names.add(nm)
        else:
            # 预算不够时同名条目也只报一次（详情一致，重复列出无意义）
            if nm and nm in rendered_names:
                continue
            dropped.append(nm or hit.entry.id)
            if nm:
                rendered_names.add(nm)

    if discovery.truncated_by_top_n:
        lines.append(f"> 另有未进入 Top-N 的命中项（按预算/数量截断）。")

    if dropped:
        lines.append(
            f"> ⚠ 预算不足，以下 {len(dropped)} 项**未展开详情**："
            f"{'、'.join(dropped)}。需要时可再次要求展开。")

    return "\n\n".join(lines)


def render_discovery_summary(discovery) -> str:
    """命中摘要（很便宜，可常驻注入 —— 让模型知道「有哪些能力可用」）。"""
    hits = discovery.hits or []
    if not hits:
        return ""
    # 按名称去重：库里常有同名不同 id 的技能，摘要里重复列出只是浪费 token
    names: list[str] = []
    seen_names: set[str] = set()
    for h in hits[:TOP_N]:
        nm = h.entry.name or h.entry.id
        if nm in seen_names:
            continue
        seen_names.add(nm)
        names.append(nm)
    return f"本轮命中能力：{'、'.join(names)}。"


def render_skills_for_prompt(state: Any, *, budget_chars: int = DEFAULT_BUDGET_CHARS) -> dict:
    """**替代全量 skills_text 的入口**。

    规则：
    - 用户**勾选了**技能 → 强制全部纳入（用户显式意图优先，不受匹配度影响），
      但详情仍受预算约束
    - 未勾选 → 按问题匹配的技能才纳入（原来这里是 0 注入）
    """
    from .catalog import KIND_SKILL

    selected = list((getattr(state, "metadata", None) or {}).get("skill_ids") or [])
    query = (getattr(state, "user_query", "") or "")

    # 已勾选项：直接构造 hit（score 给最高，保证排序在前）
    forced: list[CatalogHit] = []
    for sid in selected:
        from ...skills import get_skill_store

        try:
            item = get_skill_store().get(sid, include_body=False)
        except Exception:
            item = None
        if item and item.get("enabled", True):
            from .catalog import CatalogEntry

            forced.append(CatalogHit(
                entry=CatalogEntry(kind=KIND_SKILL, id=str(item.get("id") or sid),
                                   name=str(item.get("name") or sid),
                                   description=str(item.get("description") or ""),
                                   tags=[], detail_ref=str(item.get("id") or sid)),
                score=100, matched_terms=["用户勾选"]))

    discovered = match_catalog(query, top_n=TOP_N, kinds=[KIND_SKILL])

    # 合并去重（勾选项优先）；同时按名称去重，避免同名技能重复注入
    seen = {h.entry.id for h in forced}
    seen_names = {h.entry.name for h in forced if h.entry.name}
    deduped_discovered: list[CatalogHit] = []
    for h in discovered.hits:
        if h.entry.id in seen:
            continue
        if h.entry.name and h.entry.name in seen_names:
            continue
        seen.add(h.entry.id)
        if h.entry.name:
            seen_names.add(h.entry.name)
        deduped_discovered.append(h)
    hits = forced + deduped_discovered

    class _D:
        pass

    d = _D()
    d.hits = hits
    d.truncated_by_top_n = discovered.truncated_by_top_n
    d.unmatched_terms = discovered.unmatched_terms

    text = render_for_prompt(d, budget_chars=budget_chars,
                             title="技能（按本轮问题命中；用户勾选项优先）")
    if not text:
        return {}
    return {"active_skills": text,
            "active_skill_ids": [h.entry.id for h in hits],
            "discovery_summary": render_discovery_summary(d)}
