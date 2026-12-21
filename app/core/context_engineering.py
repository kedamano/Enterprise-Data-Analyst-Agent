"""CONTEXT-ENGINEERING/01：how-agentic 能力 cap.how-agentic.context-engineering。

上下文工程：输入预算控制、必选内容保护、压缩回读与外部归档、KV 缓存与前缀缓存复用。
解决长对话中上下文膨胀问题。

集成到 DAA 数据分析 Agent 的 context_budget / compression 流水线，作为可选叠加层：
- ContextBuilder.build：围绕任务需要设计模型输入的选择、排列与更新；
- 必选内容保护：system + state + current 不可裁剪，超预算抛 InputTooLong（不静默丢弃）；
- 压缩回读归档：旧 tool_result 超阈值后 archive.save 以内容哈希为 key 保存完整正文，
  输入副本中替换为 preview；模型需核对细节时通过 read_archive 工具回读；
- KV 缓存复用验证：固定后续 token 序列，对照完整重算与 KV 复用的词表得分；
- 前缀缓存复用：稳定内容排在输入前面，动态内容追加在后；保持措辞、段落顺序、
  消息角色、JSON 字段顺序完全一致（语义等价 ≠ token 相同）。

设计约束：
- 增量不破坏：context_budget.py / compression.py 现有逻辑保留为唯一权威；
  本层只是叠加的 ContextBuilder + ArchiveStore，现网行为 100% 不变。
- fail-open：归档/压缩/缓存验证异常均不 500，回落截断。
- 零跨请求业务状态：归档目录按请求/会话隔离。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..config import get_settings

logger = logging.getLogger("da.context.context_engineering")

# --------------------------------------------------------------------------- #
# 必选内容保护（context-engineering §I.1 / CE-010）
# --------------------------------------------------------------------------- #
class InputTooLong(RuntimeError):
    """必选内容超出预算，不静默丢弃依据。"""


@dataclass
class ContextDiagnostics:
    """构建输入的诊断信息：保留/裁剪/归档统计，供审计。"""

    total_estimated_tokens: int = 0
    budget_tokens: int = 0
    essential_tokens: int = 0
    kept_turns: int = 0
    dropped_turns: int = 0
    archived_keys: list[str] = field(default_factory=list)
    truncated_sections: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class ContextBuilder:
    """输入预算控制（context-engineering §I.1）。

    build() 围绕任务需要设计模型输入的选择、排列与更新：
    1. 保护必选内容：system + state + current（若超预算抛 InputTooLong）；
    2. 从近到远装入旧轮次（每轮先 compact 精简）；
    3. 超预算即停止；返回 diagnostics。
    """

    def __init__(self, max_input_tokens: int, reserve: int = 2000) -> None:
        self.max_input_tokens = max_input_tokens
        self.reserve = reserve  # 为输出与工具返回预留

    def build(
        self,
        history: list[dict[str, Any]],
        current_turn: dict[str, Any],
        system_msgs: list[dict[str, Any]],
        state_msgs: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], ContextDiagnostics]:
        budget = self.max_input_tokens - self.reserve
        view: list[dict[str, Any]] = list(system_msgs) + list(state_msgs)
        diag = ContextDiagnostics()
        diag.budget_tokens = budget

        essential = list(system_msgs) + list(state_msgs) + [current_turn]
        essential_tokens = self._estimate(essential)
        diag.essential_tokens = essential_tokens
        if essential_tokens > budget:
            raise InputTooLong(
                f"必选内容 {essential_tokens} tokens 超出预算 {budget} tokens"
            )

        view.extend(essential)
        # 从近到远装入旧轮次（每轮先 compact 精简）
        for turn in reversed(history):
            compacted = self._compact_turn(turn)
            if self._estimate(view + [compacted]) > budget:
                diag.dropped_turns += 1
                break
            view.append(compacted)
            diag.kept_turns += 1

        diag.total_estimated_tokens = self._estimate(view)
        return view, diag

    @staticmethod
    def _estimate(messages: list[dict[str, Any]]) -> int:
        """轻量 token 估算（中文≈1/字，英文≈4字符/token）。"""
        total = 0
        for m in messages:
            content = m.get("content", "") if isinstance(m, dict) else str(m)
            total += len(str(content)) // 4 + 4  # 每条消息固定 overhead ~4 token
        return total

    @staticmethod
    def _compact_turn(turn: dict[str, Any]) -> dict[str, Any]:
        """对旧轮次做轻量精简：保留 role/结构，content 缩减到前后各 300 字。"""
        out = dict(turn)
        content = out.get("content", "")
        if isinstance(content, str) and len(content) > 800:
            out["content"] = (
                content[:300] + f"\n...[已压缩，原 {len(content)} 字]...\n" + content[-300:]
            )
            out["_compressed"] = True
        return out


# --------------------------------------------------------------------------- #
# 压缩回读与外部归档（context-engineering §I.2 / CE-011）
# --------------------------------------------------------------------------- #
class ArchiveStore:
    """外部归档：以内容哈希为 key 保存完整正文，输入中替换为短预览。

    原消息角色、tool_call_id、结构均原样保留。模型需要核对细节时通过
    read_archive(archive_key) 回读，并哈希一致性核对防篡改。
    """

    def __init__(self, base_dir: str | Path = "data/context_archive") -> None:
        self.base = Path(base_dir)
        self.base.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path(self, key: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in key)
        return self.base / f"{safe}.json"

    def save(self, content: str) -> str:
        """保存完整正文，返回内容哈希 key。"""
        key = hashlib.sha256(content.encode("utf-8")).hexdigest()[:24]
        with self._lock:
            p = self._path(key)
            if not p.exists():
                payload = {"key": key, "content": content, "ts": time.time()}
                p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return key

    def read(self, archive_key: str) -> str:
        """回读归档正文，并做哈希一致性核对。"""
        with self._lock:
            p = self._path(archive_key)
            if not p.exists():
                raise FileNotFoundError(f"归档不存在：{archive_key}")
            payload = json.loads(p.read_text(encoding="utf-8"))
        content = payload.get("content", "")
        if hashlib.sha256(content.encode("utf-8")).hexdigest()[:24] != archive_key:
            raise ValueError("归档内容已被篡改")
        return content


def preview(content: str, key: str, max_head: int = 120, max_tail: int = 80) -> str:
    """生成短预览：保留开头 + 归档 key + 结尾，不静默截断关键条件。

    注意：preview 仅保留原文开头，无法保证覆盖所有关键条件（如否定词、
    例外条款出现在末尾）。压缩后若省略判断所需细节，模型必须再调 read_archive
    回读——若未正确触发回读则决策依据不足（CE-011）。
    """
    if len(content) <= max_head + max_tail + 40:
        return content
    head = content[:max_head]
    tail = content[-max_tail:] if max_tail else ""
    return (
        f"{head}\n...[已归档，key={key}，原 {len(content)} 字]...\n"
        f"{tail}"
    )


def archive_tool_result(
    message: dict[str, Any],
    store: ArchiveStore,
    length_threshold: int = 2000,
) -> dict[str, Any]:
    """对超过长度阈值的 tool 消息做压缩回读归档。

    保留原消息角色、tool_call_id、结构，content 替换为 preview；
    完整正文保存到外部归档，key 写进 message["_archive_key"]。
    """
    content = message.get("content", "")
    if not isinstance(content, str) or len(content) <= length_threshold:
        return message
    key = store.save(content)
    out = dict(message)
    out["content"] = preview(content, key)
    out["_archive_key"] = key
    out["_archived"] = True
    return out


# --------------------------------------------------------------------------- #
# KV 缓存复用验证（context-engineering §I.3 / CE-014）
# --------------------------------------------------------------------------- #
@dataclass
class KVCacheCheck:
    """KV 缓存复用验证结果。"""

    reuse: bool
    trajectory_score_diff: float
    samples: int
    note: str = ""


def verify_kv_cache_reuse(
    full_recalc_logits: list[list[float]],
    kv_reuse_logits: list[list[float]],
    tolerance: float = 1e-4,
) -> KVCacheCheck:
    """验证 KV 缓存复用：对照"完整重算"与"KV 复用"两条路径的词表得分。

    验证粒度是**整组词表得分而非单个 token**——最终选 token 容易掩盖其他候选
    得分的细微偏移。词表得分是浮点误差允许范围内的数值等价验证。
    单次请求耗时不可直接判断缓存效果（CE-014），需多次采样比较分布。
    """
    if not full_recalc_logits or not kv_reuse_logits:
        return KVCacheCheck(False, 0.0, 0, "空 logits，无法验证")
    n = min(len(full_recalc_logits), len(kv_reuse_logits))
    diffs: list[float] = []
    for i in range(n):
        a = full_recalc_logits[i]
        b = kv_reuse_logits[i]
        m = min(len(a), len(b))
        if m == 0:
            continue
        diffs.append(max(abs(a[j] - b[j]) for j in range(m)))
    if not diffs:
        return KVCacheCheck(False, 0.0, 0, "无有效位置可比对")
    max_diff = max(diffs)
    mean_diff = sum(diffs) / len(diffs)
    reuse = max_diff <= tolerance
    return KVCacheCheck(
        reuse=reuse,
        trajectory_score_diff=round(max_diff, 6),
        samples=len(diffs),
        note=(
            f"max_diff={max_diff:.2e}, mean_diff={mean_diff:.2e}, "
            f"{'复用通过' if reuse else '未通过，需重算'}，tolerance={tolerance}"
        ),
    )


# --------------------------------------------------------------------------- #
# 前缀缓存复用（context-engineering §I.4 / CE-010）
# --------------------------------------------------------------------------- #
def deterministic_prefix_order(
    system_directive: str,
    tool_definitions: list[dict[str, Any]],
    task_state: str,
    latest_question: str,
) -> str:
    """构造前缀缓存友好的输入顺序。

    原则：将稳定内容（系统指导、未变工具定义）排在输入前面，动态内容
    （任务状态、最新问题）追加在后面。序列化时保持工具定义、JSON 字段
    顺序的确定性——服务端匹配两次请求的共同开头并复用预填充计算。

    语义等价 ≠ token 相同：必须保持措辞、段落顺序、消息角色、JSON 字段
    顺序完全一致（CE-010）。
    """
    parts: list[str] = []
    parts.append("## 系统指导\n" + system_directive.strip())
    parts.append("## 可用工具\n")
    for td in tool_definitions:
        parts.append(
            json.dumps(td, ensure_ascii=False, sort_keys=True)
        )
    parts.append("## 任务状态\n" + task_state.strip())
    parts.append("## 最新问题\n" + latest_question.strip())
    return "\n\n".join(parts)


def prefix_cache_key(order_text: str) -> str:
    """为确定性输入计算前缀缓存 key（与输入文本绑定，排列变化则失效）。"""
    return hashlib.sha256(order_text.encode("utf-8")).hexdigest()[:24]


__all__ = [
    "ContextBuilder",
    "ContextDiagnostics",
    "InputTooLong",
    "ArchiveStore",
    "preview",
    "archive_tool_result",
    "verify_kv_cache_reuse",
    "KVCacheCheck",
    "deterministic_prefix_order",
    "prefix_cache_key",
]
