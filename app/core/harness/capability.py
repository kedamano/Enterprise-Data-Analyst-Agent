"""CAPABILITY/01：how-agentic 能力深度集成 —— Agent Loop + 工具接入 Harness。

把 E:/wiki/my-wiki/books/how-agentic/dist/references/capabilities/ 下 9 张能力
深度集成到 DAA 数据分析 Agent。本模块承担：

* agent-loop-run (cap.how-agentic.agent-loop-run)
  - 运行轨迹记录：runs/<时间戳>/ 下保存 answer.md + messages.json
  - finish_reason 校验：只接受 stop / tool_calls，拒绝截断/被拒输出
  - 循环上限控制：max_calls 上限防止死循环，耗尽后 best-effort 交付
* tool-harness-design (cap.how-agentic.tool-harness-design)
  - ToolRegistry 统一执行流水线：spec + 实现 + 幂等键集中登记，按名称索引
  - MCP 双阶段接入：connect → initialize → tools/list → registry.add；运行时
    registry.execute → remote_handler → session.call_tool → 检查 isError
  - Skill 渐进式加载：首次只暴露 skill_summary，模型判定需要后 load_skill 读取 SKILL.md
  - 工具按需发现：visible = {"discover_tools"}，无参调用返回目录，选定后加载完整 schema
  - 版本检查与原子写入：snapshot() 内容哈希版本 + 同一把锁内比对+临时文件原子替换
  - 幂等与恢复：独立幂等键（与 tool_call_id 不同）在重试间保持同一逻辑身份

设计约束（与本仓库一致）：
- 增量不破坏：execute_tool / TOOL_SPECS / REGISTRY 全部保留为唯一权威；
  本层只是在 harness 层叠加能力，现网行为 100% 不变。
- fail-open：任何能力层异常都不 500，回落现有行为。
- 零跨请求业务状态：注册表/会话轨迹是部署期静态或请求级隔离。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ...config import get_settings

logger = logging.getLogger("da.harness.capability")

# --------------------------------------------------------------------------- #
# 工具按需发现：初始仅暴露 discover_tools，选定后再加载完整 JSON Schema
# --------------------------------------------------------------------------- #
DISCOVER_TOOL = "discover_tools"
_LOAD_SKILL_TOOL = "load_skill"


@dataclass
class ToolEntry:
    """ToolRegistry 单条登记：spec + 实现 handler + 幂等键策略。"""

    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[..., Any]
    idempotent: bool = False          # 是否需要独立幂等键（写操作建议开启）
    external: bool = False            # MCP 远程工具标记
    mcp_session_id: Optional[str] = None  # 归属的 MCP session（远程工具专用）


class ToolRegistry:
    """统一执行流水线（tool-harness-design §I.1）。

    将工具说明（JSON Schema）与执行函数集中登记，通过名称索引。
    新增工具只需 add() 一处，无需在循环中添加条件分支。
    """

    def __init__(self, max_tools: int = 50) -> None:
        self.tools: dict[str, ToolEntry] = {}
        self.calls = 0
        self.max_tools = max_tools
        self._lock = threading.RLock()
        # 按需发现目录：名称 -> 简短用途（供 discover_tools 返回）
        self._directory: dict[str, str] = {}
        # 技能 -> 技能正文（SKILL.md），渐进式加载后填入
        self._skill_bodies: dict[str, str] = {}
        self._skill_loaded: set[str] = set()

    # ---- 注册与定义 ----------------------------------------------------- #
    def add(
        self,
        name: str,
        description: str,
        schema: dict[str, Any],
        handler: Callable[..., Any],
        *,
        idempotent: bool = False,
        external: bool = False,
        mcp_session_id: Optional[str] = None,
    ) -> None:
        with self._lock:
            if name in self.tools:
                raise ValueError(f"工具 {name} 已注册，拒绝覆盖")
            self.tools[name] = ToolEntry(
                name=name,
                description=description,
                schema=schema,
                handler=handler,
                idempotent=idempotent,
                external=external,
                mcp_session_id=mcp_session_id,
            )
            self._directory[name] = description

    def definitions(self) -> list[dict[str, Any]]:
        """提取名称/用途/参数规则，生成模型可见列表（函数对象不出现）。"""
        with self._lock:
            return [
                {
                    "name": n,
                    "description": e.description,
                    "parameters": e.schema,
                }
                for n, e in self.tools.items()
            ]

    def directory(self) -> dict[str, str]:
        """按需发现目录：名称 -> 简短用途。"""
        with self._lock:
            return dict(self._directory)

    # ---- 执行 ----------------------------------------------------------- #
    def execute(self, call: dict[str, Any]) -> str:
        """统一执行入口。返回 JSON 字符串（供写回 role:tool 消息）。

        幂等处理：idempotent 工具要求 call 中携带 idempotency_key；
        相同 key 的重复执行返回缓存结果，不再调用 handler。
        """
        with self._lock:
            if self.calls >= self.max_tools:
                raise RuntimeError("已达到工具调用上限")
            self.calls += 1

        try:
            name = call.get("name") or call.get("function", {}).get("name")
            raw_args = call.get("arguments") or call.get("arguments_json") or {}
            if isinstance(raw_args, str):
                arguments = json.loads(raw_args) if raw_args else {}
            else:
                arguments = dict(raw_args)
        except (ValueError, TypeError) as exc:
            return json.dumps(
                {"ok": False, "error": f"工具参数无效：{exc}"}, ensure_ascii=False
            )

        entry = self.tools.get(name)
        if entry is None:
            return json.dumps(
                {"ok": False, "error": f"未知工具：{name}"}, ensure_ascii=False
            )

        # 远程 MCP 工具：必须复用同一 session，不得提前关闭
        if entry.external and entry.mcp_session_id:
            arguments = {**arguments, "_mcp_session_id": entry.mcp_session_id}

        # 幂等键校验（独立于 tool_call_id，同一逻辑操作在重试间保持同一身份）
        idem_key = arguments.pop("idempotency_key", None) if entry.idempotent else None
        cache: dict[str, str] = getattr(self, "_idem_cache", {})
        if idem_key:
            if idem_key in cache:
                return cache[idem_key]

        try:
            # 入口层 JSON Schema 形式校验（业务字段校验仍由 handler 内部落实）
            _validate_schema(arguments, entry.schema)
            result = entry.handler(**arguments)
        except Exception as exc:  # noqa: BLE001 — 执行错误作为反馈返回，供模型调整
            result = {"ok": False, "error": f"执行失败：{exc}"}

        serialized = result if isinstance(result, str) else json.dumps(
            result, ensure_ascii=False
        )
        if idem_key:
            cache[idem_key] = serialized
            self._idem_cache = cache
        return serialized

    # ---- MCP 双阶段接入 ------------------------------------------------- #
    def mcp_connect(
        self,
        session_id: str,
        server_name: str,
        discover: Callable[[], list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        """MCP 上行阶段：connect → initialize → tools/list → registry.add(remote_handler)。

        connect 生命周期必须覆盖完整 Agent Loop，registry.add 只是把 remote_handler
        注册进本地登记表，每次实际调用仍需复用同一 MCP session（不得提前关闭）。
        """
        tools = discover() or []
        for t in tools:
            name = t.get("name") or f"mpp__{server_name}__{t.get('name', '')}"
            self.add(
                name=name,
                description=t.get("description", "外部 MCP 工具"),
                schema=t.get("inputSchema", {"type": "object", "properties": {}}),
                handler=_make_mcp_handler(session_id, name),
                idempotent=False,
                external=True,
                mcp_session_id=session_id,
            )
        return tools

    # ---- Skill 渐进式加载 ---------------------------------------------- #
    def skill_summary(self, skill_id: str, summary: str) -> None:
        """系统消息仅注册简短用途说明（skill_summary），不正文入模型。"""
        self._directory[f"skill__{skill_id}"] = summary
        self._skill_loaded.discard(skill_id)

    def load_skill(self, skill_id: str, body: str) -> str:
        """模型判定需要后调用，读取完整 SKILL.md 正文。加载 ≠ 采用，
        需结合后续工具请求和实际产物双重验证。"""
        self._skill_bodies[skill_id] = body
        self._skill_loaded.add(skill_id)
        return body

    def skill_loaded(self, skill_id: str) -> bool:
        return skill_id in self._skill_loaded


# --------------------------------------------------------------------------- #
# 版本检查与原子写入（tool-harness-design §I.2）
# --------------------------------------------------------------------------- #
class VersionedStore:
    """内容哈希版本 + 原子写入：snapshot() 按文件正文计算内容哈希作为版本；
    版本检查与写入在同一把锁内完成，防止 TOCTOU 竞争窗口。

    跨进程协调需另行处理（本锁仅保护当前进程并发）。
    """

    def __init__(self, base_dir: str | Path = "data/versioned") -> None:
        self.base = Path(base_dir)
        self.base.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
        return self.base / safe

    def snapshot(self, name: str) -> Optional[dict[str, Any]]:
        p = self._path(name)
        if not p.exists():
            return None
        content = p.read_text(encoding="utf-8")
        return {"version": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
                "content": content}

    def save(
        self,
        name: str,
        text: str,
        expected_version: Optional[str] = None,
    ) -> dict[str, Any]:
        """比对版本一致后原子替换；版本冲突返回 error('version_conflict')。"""
        p = self._path(name)
        with self._lock:
            current = self.snapshot(name)
            if expected_version is not None:
                if current is None or current["version"] != expected_version:
                    return {"ok": False, "error": "version_conflict"}
            # 临时文件写好后原子替换（完整写好后才可见，防"写一半中断"）
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, p)
            return self.snapshot(name)  # type: ignore[return-value]


def _validate_schema(arguments: dict[str, Any], schema: dict[str, Any]) -> None:
    """轻量 JSON Schema 形式校验（required / 类型 / additionalProperties）。"""
    required = schema.get("required", [])
    for k in required:
        if k not in arguments:
            raise ValueError(f"缺少必填字段：{k}")
    props = schema.get("properties", {})
    if schema.get("additionalProperties") is False:
        extra = set(arguments) - set(props)
        if extra:
            raise ValueError(f"不接受额外字段：{sorted(extra)}")
    for k, v in arguments.items():
        if k not in props:
            continue
        ptype = props[k].get("type")
        if ptype == "string" and not isinstance(v, str):
            raise ValueError(f"字段 {k} 应为字符串")
        if ptype == "integer" and not isinstance(v, int):
            raise ValueError(f"字段 {k} 应为整数")
        if ptype == "number" and not isinstance(v, (int, float)):
            raise ValueError(f"字段 {k} 应为数字")
        if ptype == "boolean" and not isinstance(v, bool):
            raise ValueError(f"字段 {k} 应为布尔")
        if ptype == "array" and not isinstance(v, list):
            raise ValueError(f"字段 {k} 应为数组")
        if ptype == "object" and not isinstance(v, dict):
            raise ValueError(f"字段 {k} 应为对象")


def _make_mcp_handler(session_id: str, name: str) -> Callable[..., Any]:
    """远程 MCP 工具的本地代理：实际调用需复用同一 MCP session。"""

    def handler(**kwargs: Any) -> dict[str, Any]:
        # 占位：真实 MCP client 接入由集成层按 server 实现；
        # 此处只把 session_id 回传，供调用方判定连接是否仍活跃。
        kwargs["_mcp_session_id"] = session_id
        kwargs["_mcp_tool"] = name
        return {"ok": False, "error": "MPC 远程调用需接入具体 MCP client",
                "session_id": session_id, "tool": name}

    return handler


# --------------------------------------------------------------------------- #
# 运行轨迹记录（agent-loop-run §I.5）
# --------------------------------------------------------------------------- #
@dataclass
class RunTrajectory:
    """单次运行轨迹：在 runs/<时间戳>/ 下保存 answer.md + messages.json。

    finally 块无论正常结束还是出错都保留已发生的请求与反馈。
    """

    def __init__(self, run_dir: Optional[str | Path] = None) -> None:
        ts = time.strftime("%Y%m%d_%H%M%S")
        self.dir = Path(run_dir or f"runs/run_{ts}")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.messages: list[dict[str, Any]] = []
        self._final_answer: Optional[str] = None
        self._ended_reason: Optional[str] = None

    def append(self, message: dict[str, Any]) -> None:
        self.messages.append(dict(message))

    def set_final(self, answer: str, ended_reason: str = "completed") -> None:
        self._final_answer = answer
        self._ended_reason = ended_reason

    def persist(self) -> dict[str, Path]:
        """无论成功/失败都写入（fail-open，写失败不抛）。"""
        written: dict[str, Path] = {}
        try:
            msgs_path = self.dir / "messages.json"
            msgs_path.write_text(
                json.dumps(self.messages, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            written["messages"] = msgs_path
        except Exception as exc:  # noqa: BLE001
            logger.warning("轨迹 messages.json 写入失败：%s", exc)
        try:
            ans_path = self.dir / "answer.md"
            ans_path.write_text(
                self._final_answer or "(无最终回答)\n",
                encoding="utf-8",
            )
            written["answer"] = ans_path
        except Exception as exc:  # noqa: BLE001
            logger.warning("轨迹 answer.md 写入失败：%s", exc)
        meta = {
            "ended_reason": self._ended_reason,
            "message_count": len(self.messages),
            "ts": time.time(),
        }
        try:
            (self.dir / "meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            written["meta"] = self.dir / "meta.json"
        except Exception as exc:  # noqa: BLE001
            logger.warning("轨迹 meta.json 写入失败：%s", exc)
        return written


def validate_finish_reason(finish_reason: Optional[str]) -> bool:
    """只接受 stop 和 tool_calls 两种结束状态，拒绝截断/被拒输出。"""
    return finish_reason in ("stop", "tool_calls")


# --------------------------------------------------------------------------- #
# 单例注册表（进程级，部署期静态）
# --------------------------------------------------------------------------- #
_TOOL_REGISTRY: Optional[ToolRegistry] = None
_VERSIONED_STORE: Optional[VersionedStore] = None


def get_tool_registry() -> ToolRegistry:
    global _TOOL_REGISTRY
    if _TOOL_REGISTRY is None:
        _TOOL_REGISTRY = ToolRegistry()
    return _TOOL_REGISTRY


def get_versioned_store() -> VersionedStore:
    global _VERSIONED_STORE
    if _VERSIONED_STORE is None:
        _VERSIONED_STORE = VersionedStore()
    return _VERSIONED_STORE


def reset_capability_state() -> None:
    """测试/评测隔离用：重置单例。"""
    global _TOOL_REGISTRY, _VERSIONED_STORE
    _TOOL_REGISTRY = None
    _VERSIONED_STORE = None
