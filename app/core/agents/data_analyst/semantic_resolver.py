"""SEMANTIC/02 语义解析器——确定性「先约束、后生成」入口（不花 LLM）。

输入用户问题 → 在语义注册表上做**子串/token 匹配**打分 → 产出：
- matched: 命中的指标（带分数，降序）
- unmatched_terms: 未能映射到任何指标的词（candidate 覆盖后剩余的片段）
- needs_clarification / clarification_questions

匹配阈值是**量出来的**（与 config.rag_min_confidence 同款标定纪律：
见 docs/specs/RAG/01-low-confidence-fallback.md §2.1.1 的注释风格）：

- 记分规则：某指标任一候选串（metric/display_name/同义词）**整串出现在问题里**
  记「强命中」= 2 分，每多一条候选整串命中 +1（封顶 5），问题里另有该指标
  的 2-gram 线索（如「营收/区域」）再 +1。只有 2-gram 线索、无整串命中 → 1 分。
- 对 4 条种子指标 + 人工对照样本逐条试分：
    * 正例（各区域营收 / 区域营收 / 各渠道订单量 / 品类营收 / 各区域客户数 /
      GMV 分析）目标指标 ≥2，且无并列目标；
    * 反例（活跃用户数 / 帮我分析一下营收）对任一指标 0~1 分。
  → 故 _KEEP_SCORE = 2：≥2 才进 matched。改阈值必须重跑
  tests/test_semantic_resolver.py 的标定用例（test_calibration_regression）。
- 保守纪律（Qubot 复盘）：**并列最高分**（如「区域内营收和渠道订单数」）
  或命中的模板参数填不满（维度参数必填且无默认、问题又没给维度）→
  一律 needs_clarification，绝不硬猜一个看待问题的角度。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .semantic_registry import SemanticMetric, SemanticRegistry, _default_registry

# 标定值（见模块 docstring）：目标指标得分 >= 2 才视为命中
_KEEP_SCORE = 2

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z][A-Za-z0-9_.-]*", re.UNICODE)
_NOISE = frozenset(("分析", "查看", "统计", "比较", "对比", "看看", "报告", "帮助",
                    "帮我", "给我", "一下", "基于", "结果", "多少", "什么", "哪个",
                    "哪个最高", "最高", "最低", "趋势", "表现", "情况", "我们", "想要",
                    "请", "给我看看"))


@dataclass
class MetricMatch:
    metric: SemanticMetric
    score: int = 0
    matched_terms: list[str] = field(default_factory=list)


@dataclass
class ResolveResult:
    matched: list[MetricMatch] = field(default_factory=list)
    unmatched_terms: list[str] = field(default_factory=list)
    needs_clarification: bool = False
    clarification_questions: list[str] = field(default_factory=list)
    # G6：命中的已沉淀口径（有则不再反问）
    resolved_caliber: Optional[dict] = None

    def best(self) -> Optional[MetricMatch]:
        return self.matched[0] if self.matched else None


def _candidates(metric: SemanticMetric) -> list[str]:
    """该指标的全部可匹配字面量（小写去重）：metric 名 + display_name + 同义词。"""
    base = [metric.metric, metric.display_name] + list(metric.synonyms or [])
    out: list[str] = []
    for s in base:
        s = str(s or "").strip().lower()
        if s and s not in out:
            out.append(s)
    return out


def _bigrams(text: str) -> set[str]:
    """中文 2-gram 线索：用于「部分命中」的低置信证据（不单独得分≥2）。"""
    outs: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]+", text or ""):
        for i in range(len(run) - 1):
            outs.add(run[i:i + 2])
    return outs


def _score_metric(query_low: str, bigrams: set[str], metric: SemanticMetric) -> tuple[int, list[str]]:
    """返回 (score, matched_terms)。整串命中 2 分起步，见模块 docstring。"""
    cands = _candidates(metric)
    strong = [c for c in cands if c in query_low]
    matched = list(strong)
    weak = any(cand in query_low or any(b in cand for b in bigrams) for cand in cands) if not strong else True
    if strong:
        score = 2 + min(len(strong) - 1, 3) + (1 if weak else 0)
    else:
        score = 1 if any(any(b in cand for b in bigrams) or cand in query_low for cand in cands) else 0
    # matched_terms: 供审计/测试阅读的命中的候选
    if weak and not matched:
        matched = [c for c in cands if any(b in c for b in bigrams) and c in query_low][:0] or \
                  ([c for c in cands if any(b in c for b in bigrams)][:1] if not strong else [])
    return score, matched[:6]


def _uncovered_terms(query_low: str, metrics: list[SemanticMetric]) -> list[str]:
    """把 candidate 都在问题里出现的片段盖掉，剩下的中文连续段即未命中词。"""
    spans: list[tuple[int, int]] = []
    for m in metrics:
        for c in _candidates(m):
            start = 0
            while True:
                i = query_low.find(c, start)
                if i < 0:
                    break
                spans.append((i, i + len(c)))
                start = i + 1
    if not spans:
        return [t for t in _TOKEN_RE.findall(query_low) if t.lower() not in _NOISE and len(t) > 1]
    spans.sort()
    merged: list[tuple[int, int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    out: list[str] = []
    pos = 0
    for s, e in merged:
        seg = query_low[pos:s]
        pos = e
        for t in _TOKEN_RE.findall(seg):
            if t.lower() not in _NOISE and len(t) > 1:
                out.append(t)
    tail = query_low[pos:]
    for t in _TOKEN_RE.findall(tail):
        if t.lower() not in _NOISE and len(t) > 1:
            out.append(t)
    return [t for t in out if not any(n in t for n in (_NOISE) if len(n) >= 2)]


_DIM_KEYWORDS = {
    "region_id": ("区域", "地区", "region"),
    "product_id": ("品类", "产品", "product", "类别"),
    "channel_id": ("渠道", "channel", "门店"),
}


def _satisfied_dims(metric: SemanticMetric, query_low: str) -> list[str]:
    """问题里明确提到的维度列（对照 allowed_dimensions 的友好词）。"""
    out: list[str] = []
    for col in (metric.allowed_dimensions or []):
        for kw in _DIM_KEYWORDS.get(col, (col,)):
            if kw in query_low:
                out.append(col)
                break
    return out


def _dimension_signal(query_low: str, metrics: list) -> str:
    """判断问题里的维度线索是「用户指定的」还是「指标名自带的」。

    多指标并列时（如「渠道订单数 和 区域客户数」），每个指标名本身就含维度词
    （渠道/区域/品类），据此判「有维度线索」会让**任何**多指标问句都不反问，
    等于取消消歧。因此这里先剔除指标名覆盖到的片段，再看**剩余文本**里
    是否还有维度词——那才是用户真正指定的查看维度。

    **时间表达不算维度线索**：「每月」「近三个月」「按年」是时间范围/粒度，
    不是切分维度。多指标 + 时间表达是合法问题（如「近三个月每月的订单量、
    GMV 与平均客单价」），反问会把它误杀掉。

    返回：``"user"``（用户指定切分维度）/ ``"metric_only"``（仅来自指标名）/ ``"none"``。
    """
    rest = query_low
    for m in metrics:
        for cand in [m.display_name, m.metric] + list(m.synonyms or []):
            c = str(cand or "").strip().lower()
            if c:
                rest = rest.replace(c, " ")
    if any(kw in rest for kws in _DIM_KEYWORDS.values() for kw in kws):
        return "user"
    if any(kw in query_low for kws in _DIM_KEYWORDS.values() for kw in kws):
        return "metric_only"
    return "none"


_TIME_HINT_RE = re.compile(
    r"(近\s*\d*\s*(?:个?[月年天周]|[年月日周天])|每\s*[月年天周]|按\s*[月年天周]|"
    r"(?:上|下|前|后)\s*\d*\s*(?:个?[月年天周])|[0-9]{4}\s*年|季度|月度|年度|周度)"
)


def _has_time_hint(query_low: str) -> bool:
    """问题是否含时间范围/粒度表达（每月、近三个月、2025年…）。"""
    return bool(_TIME_HINT_RE.search(query_low or ""))


_DIAGNOSTIC_RE = re.compile(
    r"(为什么|为何|原因|成因|拆解|归因|导致|解释了?|下降|上升|增长|下滑|"
    r"同比|环比|变化|趋势|异常|波动|找.*主要|贡献)"
)


def _is_diagnostic_query(query_low: str) -> bool:
    """是否为诊断/归因型问题。

    这类问题要的是**拆解与归因**（可能按多维度逐层下钻），不是「套模板出个数」。
    因此即便命中模板指标，也**不**因「缺查看维度」反问——那会把诊断问题
    硬塞进单指标模板，反而打断正常的下钻路径。
    """
    return bool(_DIAGNOSTIC_RE.search(query_low or ""))


def _need_dimension_clarify(metric: SemanticMetric, query_low: str) -> bool:
    """模板里必填且无默认值的「维度」参数，若问题没给出查看维度 → 需要澄清。"""
    if _is_diagnostic_query(query_low):
        return False
    for p in (metric.parameters or []):
        if p.name == "维度" and p.required and not (p.default or "").strip():
            if not _satisfied_dims(metric, query_low):
                return True
    return False


def resolve_metrics(query_text: str, registry: Optional[SemanticRegistry] = None,
                    max_matches: int = 3) -> ResolveResult:
    """确定性匹配注册表指标；未命中 / 并列 / 维度不足 → needs_clarification=True。"""
    query_low = (query_text or "").strip().lower()
    result = ResolveResult()
    if not query_low:
        result.needs_clarification = True
        result.clarification_questions = ["请描述你想分析的指标（如：区域营收、渠道订单数、品类营收排行、区域客户数）。"]
        return result
    if registry is None:
        registry = _default_registry()
    metrics = registry.list_all()
    bigrams = _bigrams(query_low)
    fallback_names = "区域营收、渠道订单数、品类营收排行、区域客户数"

    scored: list[MetricMatch] = []
    weak_only: list[MetricMatch] = []
    for m in metrics:
        score, matched_terms = _score_metric(query_low, bigrams, m)
        if score >= _KEEP_SCORE:
            scored.append(MetricMatch(metric=m, score=score, matched_terms=matched_terms))
        elif score == 1:
            weak_only.append(MetricMatch(metric=m, score=1, matched_terms=matched_terms))
    scored.sort(key=lambda mm: -mm.score)
    result.matched = scored[:max_matches]
    result.unmatched_terms = _uncovered_terms(query_low, metrics)

    if not result.matched:
        if weak_only:
            names = "、".join(mm.metric.display_name for mm in weak_only[:3])
            result.needs_clarification = True
            result.clarification_questions = [
                f"你的问题与「{names}」部分相关但未精确命中，请补充指标名或查看维度（可选：{fallback_names}）。"]
        elif metrics:
            result.needs_clarification = True
            result.clarification_questions = [
                "没找到与问题匹配的语义指标（未命中词：{}）。可选：{}。".format(
                    "、".join(result.unmatched_terms[:3]) or "（无）", fallback_names)]
        else:
            result.needs_clarification = True
            result.clarification_questions = ["当前语义注册表为空，请先录入指标模板后再分析。"]
        return result

    # 多个指标都强命中（如「区域内营收和渠道订单数对比」）。
    # 判据不是「命中几个」，而是「这个问题能不能被拆开并行做」：
    #   - 问题里已带维度（区域/品类/渠道…）→ 交给 Supervisor 并行拆子任务，**不反问**
    #     （基线录的就是 FINISH：Supervisor 拆成「按品类比订单量」「按品类比客户数」）
    #   - 问题里没有任何维度线索 → 指标歧义无法自行消歧，才反问（Qubot 纪律）
    strong_hits = [mm for mm in result.matched if mm.score >= _KEEP_SCORE]
    if len(strong_hits) > 1:
        signal = _dimension_signal(query_low, [mm.metric for mm in strong_hits])
        # 有切分维度 → 交给 Supervisor 并行拆；只有时间表达（每月/近三月）
        # 也是合法多指标问题，同样不反问。两者都没有才是真歧义。
        if signal != "user" and not _has_time_hint(query_low):
            names = "、".join(mm.metric.display_name for mm in strong_hits)
            result.needs_clarification = True
            result.clarification_questions = [
                f"你的问题同时命中多个指标（{names}），请明确要分析哪一个、按什么维度看。"]
            return result
        result.needs_clarification = False
        return result

    best = result.matched[0]

    # G6：该指标若已有**用户澄清过的口径**，直接采用，不再反问
    # （Qubot 纪律：澄清过一次，下次不再问）。与本次问句冲突时仍反问。
    try:
        from .clarify_memory import caliber_conflicts_with, lookup_clarification

        _mem = lookup_clarification(best.metric.metric)
        if _mem:
            _ans = str(_mem.get("answer") or "")
            # 结构化口径：优先用字段比对判冲突（确定性、可解释），
            # 自由文本的答案只作为否定词/跑题兜底。
            if caliber_conflicts_with(query_low, _ans, str(_mem.get("question") or ""),
                                      stored_caliber=_mem.get("caliber") or None):
                result.needs_clarification = True
                result.clarification_questions = [
                    f"你之前澄清过「{_ans}」，但这次的问题似乎要求不同口径，请确认。"]
                return result
            result.needs_clarification = False
            result.clarification_questions = []
            result.resolved_caliber = _mem
            return result
    except Exception:
        pass  # 读失败 = 当作没有记录（fail-open，行为与改造前一致）

    if _need_dimension_clarify(best.metric, query_low):
        dims = "、".join(best.metric.allowed_dimensions or ["（未配置）"])
        result.needs_clarification = True
        result.clarification_questions = [
            f"「{best.metric.display_name}」需要确定查看维度才能套模板生成 SQL，请指定：{dims}。"]
        return result

    return result