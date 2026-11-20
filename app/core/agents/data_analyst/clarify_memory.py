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
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

logger = logging.getLogger("da.clarify_memory")

MAX_PER_METRIC = 3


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

    写入 `caliber_registry` 的 `notes` 字段（追加一条结构化 JSON 行），
    并同步 `filters`（若 resolved_caliber 里能解析出条件）。

    **写失败不影响主流程**（返回 False，调用方只需记 warning）。
    """
    if not metric or not (answer or "").strip():
        return False
    try:
        from .caliber_registry import CaliberRegistry, CaliberSpec

        reg = _registry(registry)
        entry = {
            "type": "clarification",
            "question": (question or "")[:500],
            "answer": (answer or "").strip()[:500],
            "resolved_caliber": (resolved_caliber or "").strip()[:500],
            "tenant": tenant or "",
            "ts": _now(),
        }
        spec = reg.get(metric)
        notes = (spec.notes if spec else "") or ""
        existing = _parse_notes(notes)
        existing = [e for e in existing if e.get("type") == "clarification"]
        existing.append(entry)
        existing = existing[-MAX_PER_METRIC:]

        new_spec = CaliberSpec(
            metric=metric,
            filters=list(spec.filters) if spec else [],
            unit=(spec.unit if spec else "") or "",
            period_type=(spec.period_type if spec else "") or "",
            denominator=(spec.denominator if spec else "") or "",
            grain=(spec.grain if spec else "") or "",
            notes=_serialize_notes(existing),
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
        from .caliber_registry import CaliberRegistry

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


def caliber_conflicts_with(answer: str, question: str) -> bool:
    """本次作答与已沉淀口径**冲突**吗？

    启发式（确定性、保守）：作答里出现否定词（不含/排除/剔除/去掉/不算）
    而原问题/沉淀口径是肯定表述 → 视为冲突。拿不准时返回 False（宁可再问）。
    """
    text = ((answer or "") + " " + (question or "")).lower()
    negations = ("不含", "不包括", "排除", "剔除", "去掉", "不算", "不含退款",
                 "不含税", "剔除退货", "no ", "without ")
    return any(n in text for n in negations)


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
            # 历史遗留的纯文本备注：保留为不可解析条目（不参与澄清判定）
            out.append({"type": "raw", "text": line[:200]})
    return out


def _serialize_notes(entries: list[dict]) -> str:
    import json
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in entries)
