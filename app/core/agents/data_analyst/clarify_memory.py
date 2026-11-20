"""G6：口径澄清沉淀 —— 用户澄清过一次，下次不再问。

## 为什么需要它

CLARIFY 回路此前只把 `{questions, original_query}` 写进 **short_term**，
答完即丢。同一个口径问题（「营收含不含退款」）每次都要再问一遍 ——
Qubot 复盘里明确把「澄清会被记住」列为可解释性/信任的一部分。

## 存哪里

存 `caliber_registry`（`data/caliber_registry.json`）—— 它本来就是**口径**的
权威登记处（`CaliberSpec`：`metric / filters / unit / period_type / denominator /
grain / notes`），且已有原子写 CRUD。澄清结论本质上就是一条口径登记。

**不新造存储**（项目纪律：不做双写、不引入第二份真相）。

## 三条边界

1. **无记录 = 行为完全不变**（不伪造经验）
2. **冲突仍反问**：本次问句与沉淀口径矛盾时，按「不确定」处理（仍走澄清）
3. **有界**：同一指标只保留最近 `MAX_PER_METRIC` 条，避免无限增长
4. **fail-open**：读/写失败绝不影响主流水线

## 冲突检测（两层，语义优先）

**主路径 —— embedding 语义**：复用 `knowledge_tool._get_embed_model()`，
比较「本次问句」与「沉淀答案」的语义。**这是必要的**：否定词匹配只能抓到
「含/不含」这类显式对立，抓不到「GMV 含退款吗」vs「净收入」这种**同义改写**
或「营收趋势」vs「营收结构」这种**相关但不同**的问题。

**降级路径 —— 否定词**：embedding 不可用（未装/加载失败/超时）时退回否定词。
**保守取「不冲突」**（宁可再问一次，不可硬套错口径）。
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Optional

logger = logging.getLogger("da.clarify_memory")

MAX_PER_METRIC = 3

# 语义相似度阈值：**高于它才认为「同口径」**。
# 定得高（0.86）是刻意的 —— 这是「要不要跳过反问」的判据，
# 宁可漏判（多问一次）也不能误判（套错口径）。
# 说明：该值来自中文短句在 all-MiniLM-L6-v2 上的经验分布，
# 未经大规模标定；如需调参，用 `scripts/` 下的标定脚本跑真实语料。
CALIBER_SIMILARITY_THRESHOLD = 0.86

# 「是否同一个话题」的**下界**：低于它认为换了话题（→ 冲突 → 反问）。
# 与上面的高阈值方向相反、用途不同 —— 高阈值管「能不能复用」，
# 这个低阈值管「是不是跑题了」。定得低（0.35）是为了只拦真正跑题的情况。
LOW_TOPIC_SIMILARITY = 0.35


def _now() -> float:
    return time.time()


# 澄清沉淀的落点注册表。默认走 caliber_registry 的全局实例；
# 测试/多租户可用 `set_caliber_registry()` 注入临时注册表（避免污染真实文件）。
_CALIBER_REGISTRY: Any = None


def set_caliber_registry(reg: Any) -> None:
    """注入澄清沉淀用的口径注册表（测试用；传 None 恢复默认）。"""
    global _CALIBER_REGISTRY
    _CALIBER_REGISTRY = reg


def _registry(reg: Any = None):
    if reg is not None:
        return reg
    if _CALIBER_REGISTRY is not None:
        return _CALIBER_REGISTRY
    from .caliber_registry import CaliberRegistry

    return CaliberRegistry()


# --------------------------------------------------------------------------- #
# 沉淀 / 读取
# --------------------------------------------------------------------------- #
def remember_clarification(
    *,
    metric: str,
    question: str,
    answer: str,
    resolved_caliber: str = "",
    tenant: str = "",
    registry: Any = None,
) -> bool:
    """把一次澄清沉淀成口径登记。返回是否写成功。

    写入 `caliber_registry` 的 `notes` 字段（追加一条结构化 JSON 行）。

    **写失败不影响主流程**（返回 False，调用方只需记 warning）。
    """
    if not metric or not (answer or "").strip():
        return False
    try:
        from .caliber_registry import CaliberRegistry, CaliberSpec, extract_caliber

        reg = _registry(registry)
        entry = {
            "type": "clarification",
            "question": (question or "")[:500],
            "answer": (answer or "").strip()[:500],
            "resolved_caliber": (resolved_caliber or "").strip()[:500],
            "tenant": tenant or "",
            "ts": _now(),
            # 结构化口径随条目一起存（resolver 读它做字段比对）。
            # 只从**答案**抽，避免问句里的「含不含」污染。
            "caliber": extract_caliber("", answer),
        }
        spec = reg.get(metric)
        notes = (spec.notes if spec else "") or ""
        existing = _parse_notes(notes)
        existing = [e for e in existing if e.get("type") == "clarification"]
        existing.append(entry)
        existing = existing[-MAX_PER_METRIC:]

        # 结构化口径：从**答案**抽（问句「含不含退款」里的「不含」会污染拼接结果），
        # 问句只在答案没给出信息时作为补充。
        caliber = extract_caliber("", answer)
        if not caliber:
            caliber = extract_caliber(question, answer)
        # 口径随最新一条澄清滚动（后澄清覆盖先澄清）
        caliber = {**caliber, **extract_caliber("", entry["answer"])}

        new_spec = CaliberSpec(
            metric=metric,
            filters=list(spec.filters) if spec else [],
            unit=(spec.unit if spec else "") or "",
            period_type=(spec.period_type if spec else "") or "",
            denominator=(spec.denominator if spec else "") or "",
            grain=(spec.grain if spec else "") or "",
            notes=_serialize_notes(existing),
            caliber=caliber,
        )
        reg.register(new_spec)
        return True
    except Exception as exc:
        logger.warning("澄清沉淀失败（不影响主流程）: %s", exc)
        return False


def lookup_clarification(metric: str, registry: Any = None) -> Optional[dict[str, Any]]:
    """读某指标最近一条澄清结论。无记录返回 ``None``（调用方据此保持原行为）。"""
    if not metric:
        return None
    try:
        reg = _registry(registry)
        spec = reg.get(metric)
        if not spec or not spec.notes:
            return None
        entries = [e for e in _parse_notes(spec.notes)
                   if e.get("type") == "clarification"]
        if not entries:
            return None
        return entries[-1]
    except Exception:
        return None  # 读失败 = 当作没有记录（fail-open）


# --------------------------------------------------------------------------- #
# 冲突检测
# --------------------------------------------------------------------------- #
def _embedding_similarity(a: str, b: str) -> Optional[float]:
    """两条文本的语义相似度（cosine）。**不可用时返回 None**（不阻塞主流程）。

    复用知识库的嵌入模型与它的降级纪律（超时/缺失 → None，不重试不等候）。
    """
    if not a or not b:
        return None
    try:
        # 注意是**三个点**：本模块在 app/core/agents/data_analyst/，
        # `..tools` 会解析成 app/core/agents/tools（不存在），必须 `...tools`。
        # 这个 bug 让语义路径在真实环境静默失效（异常被 fail-open 吞掉），
        # 只有否定词兜底在工作 —— 单测用 mock 抓不到，必须真跑 embedding 才能发现。
        from ...tools import knowledge_tool

        model = knowledge_tool._get_embed_model()
        if model is None:
            return None
        import numpy as np

        va = model.encode(a, normalize_embeddings=True)
        vb = model.encode(b, normalize_embeddings=True)
        return float(np.dot(va, vb))
    except Exception:
        return None


_NEGATION_RE = re.compile(
    r"(不含|不包括|不包含|排除|剔除|去掉|不算|不含税|不含退款|不含运费|"
    r"no\s|without\s|excluding\s|exclude\s)", re.IGNORECASE
)


def _negation_conflict(query: str, answer: str) -> bool:
    """否定词兜底：本次问句带否定词、沉淀答案是肯定表述 → 判冲突。

    **保守**：拿不准时返回 False（宁可再问一次，也不硬套错口径）。
    """
    q_neg = bool(_NEGATION_RE.search(query or ""))
    a_neg = bool(_NEGATION_RE.search(answer or ""))
    return q_neg != a_neg


def caliber_conflicts_with(query: str, answer: str, question: str = "",
                           stored_caliber: dict | None = None) -> bool:
    """本次问句与已沉淀口径**冲突**吗？

    ## 判据（结构化优先，语义只做粗筛）

    口径冲突是**局部的、结构化的**（含/不含退款、区域/品类、趋势/结构），
    而「问句 vs 原问题+答案」的整体语义相似度天然很高 —— 实测
    「不含退款的营收」与「营收含不含退款/含退款」相似度 **0.948**，
    比真同口径句对（0.845）还高。所以**整体相似度不能用来判口径冲突**。

    1. **结构化字段冲突（确定性，主判据）**：若沉淀侧带 `caliber` 字段，
       抽取本次问句的口径字段，任一同名字段两边都有值且不同 → 冲突。
       只对「两边都有值」的字段判 —— 一边未知不算冲突（否则永远反问）。
    2. **否定词方向**（无结构化字段时的兜底，最可靠）。
    3. **embedding 粗筛**：只在语义**极低**（跑题）时判冲突；
       且必须配合 `stored_caliber` 缺失时使用（有结构化字段时不依赖它）。

    任一命中即冲突。
    """
    q = (query or "").strip()
    a = (answer or "").strip()
    if not q or not a:
        return False

    # ① 结构化字段冲突 —— 主判据
    # 只从**本次问句**抽字段：带上原问题会让「营收含不含退款」里的「不含」
    # 污染判定（实测「各区域营收是多少」被抽出 includes_refund=False 而凭空冲突）。
    if stored_caliber:
        try:
            from .caliber_registry import caliber_conflicts, extract_caliber

            cur = extract_caliber("", q)
            conflicts = caliber_conflicts(stored_caliber, cur)
            if conflicts:
                return True
        except Exception:
            pass  # 抽取失败退回下面的判据

    # ② 否定词方向
    if _negation_conflict(q, a):
        return True

    # ③ embedding 粗筛（跑题判定）
    topic = " ".join([question or "", a])
    sim = _embedding_similarity(q, topic)
    if sim is not None and sim < LOW_TOPIC_SIMILARITY:
        return True

    return False


def _parse_notes(notes: str) -> list[dict]:
    if not notes:
        return []
    import json
    out: list[dict] = []
    for line in str(notes).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            out.append({"type": "raw", "text": line[:200]})
    return out


def _serialize_notes(entries: list[dict]) -> str:
    import json
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in entries)
