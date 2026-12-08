"""G10：发现层（Catalog）—— 指标 + 技能 + 方法文件的「目录」。

## 为什么需要它

改造前，技能是**全量注入**的：用户勾选的技能正文全部拼进本轮提示词
（靠 `skill_max_chars` / `skill_max_per_request` 截断）。指标模板同理。
问题是：**上下文里 90% 的内容与本轮任务无关**，既烧预算又稀释注意力。

参考 WorkBuddy「专家目录页」的可借鉴点：**名称 + 简介 + 标签 → 命中 → 按需加载详情**。
本模块实现同构的两层：

- **发现层**（常驻，便宜）：`name` / `description` / `tags`
- **执行层**（命中才加载，贵）：`sql_template` / 参数约束 / 技能正文 / 方法文件

## 三条硬纪律

1. **匹配必须确定性、零 LLM** —— 不许为了「更聪明」去调模型（成本与延迟都不可控）
2. **未命中项不占预算** —— 只渲染命中项的详情
3. **预算不足要显式标注** —— 静默截断会让模型以为自己看到了全部
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

logger = logging.getLogger("da.catalog")

# 目录条目类别
KIND_METRIC = "metric"
KIND_SKILL = "skill"
KIND_METHOD = "method"

_METHOD_DIR = "skills/enterprise-data-analysis/references"

# 匹配用噪声词（太短或太泛的 token 不参与打分）
_NOISE = {
    "的", "了", "是", "在", "和", "与", "及", "或", "我", "你", "他", "它",
    "这", "那", "有", "个", "为", "上", "下", "中", "对", "就", "都", "也",
    "the", "a", "an", "of", "to", "in", "for", "and", "or", "is", "are",
}


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #
@dataclass
class CatalogEntry:
    """一条目录项。**只含发现层字段**，详情按需再取。"""

    kind: str                       # metric / skill / method
    id: str
    name: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    detail_ref: str = ""            # 详情从哪取（指标 id / 技能 id / 文件路径）

    def discoverable_text(self) -> str:
        """参与匹配的文本（名称 + 描述 + 标签 + id）。"""
        parts = [self.name, self.description, " ".join(self.tags), self.id]
        return " ".join(p for p in parts if p)


@dataclass
class Catalog:
    entries: list[CatalogEntry] = field(default_factory=list)
    fingerprint: str = ""

    def by_kind(self, kind: str) -> list[CatalogEntry]:
        return [e for e in self.entries if e.kind == kind]

    def __len__(self) -> int:
        return len(self.entries)


@dataclass
class CatalogHit:
    entry: CatalogEntry
    score: int
    matched_terms: list[str] = field(default_factory=list)


@dataclass
class Discovery:
    hits: list[CatalogHit] = field(default_factory=list)
    unmatched_terms: list[str] = field(default_factory=list)
    truncated_by_top_n: bool = False


# --------------------------------------------------------------------------- #
# 构建
# --------------------------------------------------------------------------- #
def _tags_of(text: str, *, limit: int = 8) -> list[str]:
    """从文本抽标签：中文连续片段 + ASCII 词。

    中文片段上限放到 20 字 —— 方法文件的标题（「实验设计与增长分析（A/B、灰度、早停）」）
    被 8 字上限切成「实验设计与增长分」，匹配「实验怎么做」就断了。
    保留完整短语才能让发现层真正可用。
    """
    toks = re.findall(r"[\u4e00-\u9fff]{2,20}|[A-Za-z][A-Za-z0-9_\-]{2,}", text or "")
    out: list[str] = []
    for t in toks:
        tl = t.lower()
        if tl in _NOISE:
            continue
        if tl not in [o.lower() for o in out]:
            out.append(t)
        if len(out) >= limit:
            break
    return out


def _metric_entries() -> list[CatalogEntry]:
    out: list[CatalogEntry] = []
    try:
        from .semantic_registry import SemanticRegistry

        for m in SemanticRegistry().list_all():
            tags = list(m.synonyms or [])
            tags += [f"维度:{d}" for d in (m.allowed_dimensions or [])]
            if m.grain:
                tags.append(f"粒度:{m.grain}")
            out.append(CatalogEntry(
                kind=KIND_METRIC, id=m.metric,
                name=m.display_name or m.metric,
                description=m.description or "",
                tags=_dedup_tags(tags),
                detail_ref=m.metric,
            ))
    except Exception:
        logger.info("指标目录构建跳过（注册表不可读）", exc_info=True)
    return out


def _skill_entries() -> list[CatalogEntry]:
    out: list[CatalogEntry] = []
    try:
        from ...skills import get_skill_store

        for it in get_skill_store().list(include_body=False):
            if not it.get("enabled", True):
                continue
            out.append(CatalogEntry(
                kind=KIND_SKILL, id=str(it.get("id") or it.get("name")),
                name=str(it.get("name") or ""),
                description=str(it.get("description") or ""),
                tags=_tags_of(f"{it.get('name')} {it.get('description')}"),
                detail_ref=str(it.get("id") or ""),
            ))
    except Exception:
        logger.info("技能目录构建跳过（技能库不可读）", exc_info=True)
    return out


def _method_entries() -> list[CatalogEntry]:
    """方法文件也进目录 —— 它们是「按需加载的方法论」。"""
    out: list[CatalogEntry] = []
    try:
        import pathlib

        base = pathlib.Path(__file__).parent.parent.parent  # app/core
        refs = base / "prompts" / "data_analyst" / _METHOD_DIR
        if not refs.is_dir():
            return out
        for p in sorted(refs.glob("*.md")):
            raw = p.read_text(encoding="utf-8", errors="replace")
            name = p.stem
            # 从 frontmatter / 首个标题抽描述
            desc = ""
            for line in raw.splitlines()[:40]:
                s = line.strip()
                if s.startswith("# "):
                    desc = s.lstrip("# ").strip()
                    break
            out.append(CatalogEntry(
                kind=KIND_METHOD, id=f"method:{p.stem}",
                name=desc or p.stem,
                description="",
                tags=_tags_of(raw[:1200]),
                detail_ref=str(p),
            ))
    except Exception:
        logger.info("方法目录构建跳过", exc_info=True)
    return out


def build_catalog() -> Catalog:
    """聚合三类条目。**进程级缓存**（文件内容变化概率低，且构建要读盘）。"""
    entries = _metric_entries() + _skill_entries() + _method_entries()
    blob = "\n".join(
        f"{e.kind}|{e.id}|{e.name}|{e.description}|{' '.join(e.tags)}" for e in entries
    )
    fp = hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]
    return Catalog(entries=entries, fingerprint=fp)


_CATALOG: Optional[Catalog] = None
_CATALOG_LOCK = threading.Lock()


def get_catalog() -> Catalog:
    """进程级缓存的目录。并发安全。"""
    global _CATALOG
    if _CATALOG is None:
        with _CATALOG_LOCK:
            if _CATALOG is None:
                _CATALOG = build_catalog()
    return _CATALOG


def reset_catalog_cache() -> None:
    """测试/热更新用。"""
    global _CATALOG
    with _CATALOG_LOCK:
        _CATALOG = None


# --------------------------------------------------------------------------- #
# 匹配（确定性、零 LLM）
# --------------------------------------------------------------------------- #
def _bigrams(text: str) -> set[str]:
    t = re.sub(r"[^\w\u4e00-\u9fff]", "", (text or "").lower())
    if len(t) < 2:
        return {t} if t else set()
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _tokens(text: str) -> list[str]:
    """匹配用 token。

    中文按**连续片段**取（2–8 字），不再逐 2-gram 切碎 —— 碎词（「验怎」）
    既匹配不到「实验设计」，又会让 unrelated query 靠 bigram 蒙中。
    """
    return [t.lower() for t in re.findall(
        r"[\u4e00-\u9fff]{2,8}|[A-Za-z][A-Za-z0-9_\-]{2,}", text or "")
        if t.lower() not in _NOISE]


# 发现层关键词表：把口语问句锚定到**域**上（不是锚定到具体条目）。
# 值是 kind 前缀：metric- 表示「优先匹配指标」，method: 表示「匹配这些方法文件」。
#
# 为什么需要：中文不分词时「实验怎么做」是**一个** token，永远匹配不到「实验设计」。
# 为什么用 kind 前缀：如果锚到具体条目，「营收」会把指标「区域营收」挤掉，
# 让口径问题被路由到财务方法（实测）。所以：指标类锚点只加**指标**，
# 方法类锚点只加**方法**，两者不抢。
_ANCHORS: dict[str, list[tuple[str, str]]] = {
    # 指标类（metric-）
    "营收": [("metric", "区域营收"), ("metric", "品类营收排行")],
    "订单": [("metric", "渠道订单数")],
    "客户数": [("metric", "区域客户数")],
    "客单价": [("metric", "渠道订单数")],
    # 方法类（method:）
    "实验": [("method", "experimentation"), ("method", "statistical-rigor")],
    "图表": [("method", "chart-selection"), ("method", "visualization-engineering")],
    "可视化": [("method", "visualization-engineering"), ("method", "chart-selection")],
    "预算": [("method", "fpa"), ("method", "finance")],
    "预测": [("method", "fpa"), ("method", "finance")],
    "归因": [("method", "decomposition")],
    "拆解": [("method", "decomposition")],
    "口径": [("method", "metric-contracts")],
    "报告": [("method", "decision-briefs")],
    "简报": [("method", "decision-briefs")],
    "管道": [("method", "sales-pipeline")],
    "商机": [("method", "sales-pipeline")],
    "财务": [("method", "finance")],
    "成本": [("method", "finance")],
    "漏斗": [("method", "sales-pipeline")],
    "留存": [("method", "statistical-rigor")],
    "陷阱": [("method", "pitfalls")],
}


def score_entry(query_low: str, q_bigrams: set[str], entry: CatalogEntry) -> tuple[int, list[str]]:
    """打分：**强命中优先**（锚点命中），bigram 只作辅助。

    锚点表把口语问句（「实验怎么做」）映射到 kind + 目标条目，
    解决中文不分词时 token 相交失效的问题。
    只有 bigram 命中**不算命中** —— 中文 2-gram 太宽松（「今天天气怎么样」会蒙中）。
    """
    text = entry.discoverable_text().lower()
    name_low = entry.name.lower()
    id_low = entry.id.lower()

    strong: list[str] = []

    # ① 锚点表（手写，覆盖口语问句 → 域）
    for anchor, targets in _ANCHORS.items():
        if anchor not in query_low:
            continue
        for want_kind, want in targets:
            w = want.lower()
            if want_kind == "metric":
                if entry.kind != "metric":
                    continue
            else:
                if entry.kind != "method":
                    continue
            if w in name_low or w == id_low or (w in text and w in want):
                strong.append(anchor)
                break

    # ② 标签**双向子串**命中（无需手写词表，方法文件自己的标签即覆盖）
    #    单向包含对中文变体无效：标签「早停规则」vs 问句「早停」——
    #    `标签 in 问句` 不成立，`问句词 in 标签` 才成立。两个方向都判。
    #
    #    **但必须过 bigram 确认**：中文 2 字滑窗极宽松，「今天天气怎么样」
    #    会蒙中标签「口径可能不可比」里的「口径」（实测）。所以标签命中后
    #    再要求「问句与条目文本有 ≥1 个共同 2-gram」，否则不算。
    for tag in entry.tags:
        t = str(tag or "").strip().lower()
        if len(t) < 2 or not _tag_enabled(tag):
            continue
        if t in query_low or query_low_has_token(query_low, t):
            # 确认：问句与该**标签本身**有共同 2-gram（不是与整段文本 ——
            # 整段文本会让「口径可能不可比」这类长标签在全文里必然沾上
            # 「口径」的 bigram，等于没确认）。标签短（≤12 字），足够判别。
            tag_bigrams = {t[i:i + 2] for i in range(len(t) - 1)}
            if (tag_bigrams & q_bigrams) - _STOP_BIGRAMS:
                strong.append(t)
                break

    if not strong:
        return 0, []
    weak = sum(1 for b in q_bigrams if b in text)
    return len(set(strong)) * 3 + (1 if weak else 0), sorted(set(strong))[:5]


# 标签里「加载时机」这类是文件结构的元信息，不参与语义匹配
_TAG_SKIP = {"加载时机", "一句话"}

# 通用疑问/功能词：它们与业务无关，单独构成 bigram 时不许作为命中依据。
# 实测踩坑：「这个数怎么算的」vs「今天天气怎么样」共享 bigram「怎么」→ 误命中。
_STOP_BIGRAMS = {
    "怎么", "怎样", "如何", "什么", "哪些", "哪个", "是不是", "能不能",
    "可以", "需要", "想要", "请问", "帮我", "分析", "看看", "一下",
    "the ", "ing", "ion", "ent", "for", "wit", "tho", "ose", "hat",
}


def _tag_enabled(tag: Any) -> bool:
    return str(tag).strip() not in _TAG_SKIP


def query_low_has_token(query_low: str, tag: str) -> bool:
    """问句里是否有**任意 ≥2 字的连续子串**落在标签内。

    例：tag=「早停规则」，query=「实验早停怎么做」→ 「早停」在 tag 内 → 命中。
    实现：滑窗取问句里所有 2..min(8,len(tag)) 字子串，任一在 tag 中即算。

    **ASCII 片段必须 ≥3 字符**（BUGFIX）：2 字符 ASCII 片段在英文里是
    任意两个字母的组合——问句 "xyz 无关问句 abc" 里的 "ab" 正好落在标签
    "database" 里 → 无关问句被判为命中 database-expert 技能，
    ``test_no_hits_renders_empty`` 假红。中文不受此限（2 字词有意义）。
    """
    if not query_low or not tag:
        return False
    n = len(query_low)
    for size in (2, 3, 4):
        if size > len(tag):
            break
        for i in range(0, max(0, n - size + 1)):
            piece = query_low[i:i + size]
            # 只比较「像词」的片段（全中文或全 ASCII），避免跨语噪声
            if not _is_wordish(piece):
                continue
            # 纯 ASCII 片段：2 字符太短，误命中率高（见 docstring）
            if size == 2 and piece.isascii():
                continue
            if piece in tag:
                return True
    return False


def _is_wordish(s: str) -> bool:
    if not s:
        return False
    cjk = sum(1 for c in s if "\u4e00" <= c <= "\u9fff")
    asc = sum(1 for c in s if c.isascii() and (c.isalnum() or c in "_-"))
    return cjk == len(s) or asc == len(s)


def match_catalog(query: str, catalog: Optional[Catalog] = None, *,
                  top_n: int = 5, kinds: Optional[Iterable[str]] = None) -> Discovery:
    """按匹配度排序取 Top-N。**未命中项不占预算**由调用方渲染时保证。"""
    cat = catalog or get_catalog()
    q = (query or "").strip().lower()
    if not q:
        return Discovery()

    q_bigrams = _bigrams(q)
    want = set(kinds) if kinds else None
    hits: list[CatalogHit] = []
    covered: set[str] = set()
    for e in cat.entries:
        if want and e.kind not in want:
            continue
        score, terms = score_entry(q, q_bigrams, e)
        if score > 0:
            hits.append(CatalogHit(entry=e, score=score, matched_terms=terms))
            covered.update(terms)

    hits.sort(key=lambda h: h.score, reverse=True)
    truncated = len(hits) > top_n
    hits = hits[:top_n]

    unmatched = [t for t in _tokens(q) if t not in covered]
    return Discovery(hits=hits, unmatched_terms=unmatched[:5],
                     truncated_by_top_n=truncated)


def _dedup_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    for t in tags:
        s = str(t or "").strip()
        if s and s.lower() not in [o.lower() for o in out]:
            out.append(s)
    return out[:12]
