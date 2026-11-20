"""MCP 客户端 → Agent 工具表桥接（P1-3）。

把**已配置且只读**的外部 MCP server 暴露的工具，以 ``mcp__<server>__<tool>``
命名空间注册进 ``REGISTRY``，让 Planner/Executor 能像内置工具一样调用。
**安全不在这里**：调用仍统一走 ``app.core.tools.execute_tool``（限流 / RBAC /
审计 / 脱敏 / 截断），本模块只负责发现、命名与传输。

三条硬边界：
1. ``read_only`` 必须是 server 配置里**显式**的 ``true``；缺省/其它值一律跳过。
2. ``probe`` 失败只记 warning，不抛异常、不阻塞主链路（lazy，首次调用才探测）。
3. 外部返回是**不可信输入**：只保留 ``rows`` 形状，交给内置同一套
   ``_cap_output`` / ``apply_masking``；原始 ``text``/``structured`` 绝不透传。
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

logger = logging.getLogger("da.mcp.registry")

NAMESPACE_PREFIX = "mcp__"
_PROBE_CACHE_TTL_S = 300.0
_PROBE_FAILURE_TTL_S = 60.0
_MAX_CELL_CHARS = 2000

_cache_lock = threading.Lock()
_probe_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def _settings():
    from ....config import get_settings

    return get_settings()


def _fingerprint(server: dict[str, Any]) -> str:
    """配置指纹：server 配置一变，缓存必须失效（不能拿旧工具表调新 server）。"""
    payload = json.dumps(server, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _cache_key(server: dict[str, Any]) -> str:
    return f"{server.get('id') or server.get('name') or ''}:{_fingerprint(server)}"


def load_enabled_servers() -> list[dict[str, Any]]:
    """从 ``mcp_servers_path`` 读已启用 server（总开关关闭时返回空表）。"""
    try:
        if not bool(getattr(_settings(), "mcp_servers_enabled", True)):
            return []
        from .store import get_mcp_server_store

        return [s for s in get_mcp_server_store().list() if s.get("enabled", True)]
    except Exception as exc:  # pragma: no cover - 防御路径
        logger.warning("MCP server 配置读取失败，外部工具暂不可用：%s", exc)
        return []


def _clear_probe_cache() -> None:
    """测试/配置热更新用：清空进程级 probe 缓存。"""
    with _cache_lock:
        _probe_cache.clear()


def probe_cached(server: dict[str, Any], timeout_s: float,
                 probe_fn: Optional[Callable[..., dict[str, Any]]] = None) -> dict[str, Any]:
    """按 ``server_id + 配置指纹`` 缓存 ``probe`` 结果。

    成功缓存 5 分钟、失败只缓存 60 秒——冷启动几十秒的 npx 不能每次调用都重付；
    但失败的 server 修好后也要能较快恢复，不能永久判死。
    """
    key = _cache_key(server)
    now = time.monotonic()
    with _cache_lock:
        hit = _probe_cache.get(key)
        if hit and hit[0] > now:
            return dict(hit[1])
    fn = probe_fn
    if fn is None:
        from .client import probe as fn  # type: ignore[no-redef]
    try:
        result = fn(server, timeout_s)
        if not isinstance(result, dict):
            result = {"ok": False, "tools": [], "tool_count": 0,
                      "error": "probe 返回了非 dict 结果", "error_kind": "protocol"}
    except Exception as exc:  # probe 契约是“永不抛”，但注入的 fake/未来实现仍可能抛
        result = {"ok": False, "tools": [], "tool_count": 0,
                  "error": f"{type(exc).__name__}: {exc}", "error_kind": "exception"}
    ttl = _PROBE_CACHE_TTL_S if result.get("ok") else _PROBE_FAILURE_TTL_S
    with _cache_lock:
        _probe_cache[key] = (now + ttl, dict(result))
    return dict(result)


def _invoke_with_timeout(fn: Callable[[], Any], timeout_s: float) -> dict[str, Any]:
    """给注入的 call_fn 加一层硬墙钟（真实 call_tool 自身已有 asyncio 超时）。"""
    box: dict[str, Any] = {}

    def _target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - 传输层任何异常都转结果
            box["error"] = exc

    worker = threading.Thread(target=_target, daemon=True, name="mcp-tool-call")
    worker.start()
    worker.join(max(0.05, float(timeout_s)))
    if worker.is_alive():
        return {"ok": False, "error": f"调用超时（>{timeout_s:.0f}s）",
                "error_kind": "timeout"}
    if "error" in box:
        exc = box["error"]
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "error_kind": "exception"}
    value = box.get("value")
    return value if isinstance(value, dict) else {"ok": False, "error": "MCP 返回了非 dict 结果"}


def _payload_of(result: dict[str, Any]) -> Any:
    structured = result.get("structured")
    if structured is not None:
        return structured
    text = result.get("text")
    if isinstance(text, str) and text.strip():
        try:
            return json.loads(text)
        except Exception:
            return None
    return None


def _cell(value: Any) -> Any:
    """单元格有界化：嵌套容器转 JSON 字符串，让既有脱敏能看到内部的电话/邮箱。"""
    if isinstance(value, (dict, list)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:
            text = str(value)
        return text[:_MAX_CELL_CHARS] + ("…[截断]" if len(text) > _MAX_CELL_CHARS else "")
    if isinstance(value, str) and len(value) > _MAX_CELL_CHARS:
        return value[:_MAX_CELL_CHARS] + "…[截断]"
    return value


def _normalise_result(result: dict[str, Any]) -> dict[str, Any]:
    """把外部返回规整成 `execute_tool` 已有的脱敏形状（顶层 rows）。

    `apply_masking` 只处理 `rows/enums/columns`。若把原始 ``structured``/``text``
    原样塞进 ToolResult.output，PII 会绕过单一脱敏收口。所以这里**只保留**
    rows（单元格有界、嵌套容器转字符串），不落原始 payload。
    """
    out: dict[str, Any] = {"ok": bool(result.get("ok", True))}
    payload = _payload_of(result)
    text = result.get("text") if isinstance(result.get("text"), str) else ""

    if isinstance(payload, list):
        out["rows"] = [_cell(x) if not isinstance(x, dict)
                       else {str(k): _cell(v) for k, v in x.items()}
                       for x in payload]
    elif isinstance(payload, dict) and isinstance(payload.get("rows"), list):
        out["rows"] = [{str(k): _cell(v) for k, v in row.items()}
                       if isinstance(row, dict) else _cell(row)
                       for row in payload["rows"]]
        if isinstance(payload.get("columns"), list):
            out["columns"] = payload["columns"]
        elif out["rows"] and isinstance(out["rows"][0], dict):
            out["columns"] = list(out["rows"][0])
    elif isinstance(payload, dict):
        out["rows"] = [{str(k): _cell(v) for k, v in payload.items()}]
        out["columns"] = list(payload)
    elif payload is not None:
        out["rows"] = [{"value": _cell(payload)}]
        out["columns"] = ["value"]
    elif text:
        # 纯文本结果：放进 rows，才能让既有 mask_rows 掩掉其中的电话/邮箱。
        out["rows"] = [{"text": _cell(text)}]
        out["columns"] = ["text"]
    else:
        out["rows"] = []

    if not out["ok"]:
        out["rows"] = out["rows"] or [
            {"error": _cell(str(result.get("error") or text or "MCP tool error"))}]
        out["error"] = "MCP 工具调用失败"
        if result.get("error_kind"):
            out["error_kind"] = result["error_kind"]
    return out


@dataclass
class MCPToolBinding:
    """一个外部工具的可调用绑定（元数据只读，便于测试断言/溯源）。"""

    name: str
    server_id: str
    tool_name: str
    server: dict[str, Any]
    input_schema: dict[str, Any]
    description: str = ""
    timeout_s: float = 30.0
    is_external: bool = field(default=True, init=False)

    @property
    def spec(self):
        """外部工具规格：只读数据面，限流/审计与内置工具同一套契约。"""
        from ...tools.specs import ToolPermission, ToolSpec

        return ToolSpec(
            name=self.name,
            description=self.description or f"MCP tool {self.tool_name}",
            permission=ToolPermission.READ_DATA,
            timeout_s=max(1, int(round(self.timeout_s))),
            data_scope=f"mcp:{self.server_id}",
            rate_limit_per_min=30,
            input_schema=self.input_schema or {"type": "object", "properties": {}},
        )

    def __call__(self, params: dict[str, Any]) -> dict[str, Any]:
        """返回内置工具同形状的 dict（``ok/rows``），由 execute_tool 收口。"""
        return self.invoke(params)

    def invoke(self, params: dict[str, Any],
               call_fn: Optional[Callable[..., dict[str, Any]]] = None) -> dict[str, Any]:
        args = dict(params or {})
        try:
            if call_fn is None:
                from .client import call_tool

                result = call_tool(self.server, self.tool_name, args, self.timeout_s)
            else:
                result = _invoke_with_timeout(
                    lambda: call_fn(self.server, self.tool_name, args, self.timeout_s),
                    self.timeout_s,
                )
        except Exception as exc:  # 传输异常也要变成“结果”
            return {"ok": False, "rows": [], "error": f"{type(exc).__name__}: {exc}",
                    "error_kind": "exception"}
        if not isinstance(result, dict):
            return {"ok": False, "rows": [], "error": "MCP 返回了非 dict 结果"}
        return _normalise_result(result)


def build_mcp_tools_report(
    timeout_s: Optional[float] = None,
    servers: Optional[list[dict[str, Any]]] = None,
    probe_fn: Optional[Callable[..., dict[str, Any]]] = None,
) -> tuple[dict[str, MCPToolBinding], list[dict[str, Any]]]:
    """探测并构造外部工具绑定，返回 ``(bindings, skipped)``。

    ``skipped`` 记录未注册原因（只读未声明 / 探测失败），供 API 与排障展示。
    **任何 server 失败都不影响其它 server。**
    """
    if timeout_s is None:
        timeout_s = float(getattr(_settings(), "mcp_client_timeout_s", 30.0) or 30.0)
    if servers is None:
        servers = load_enabled_servers()

    bindings: dict[str, MCPToolBinding] = {}
    skipped: list[dict[str, Any]] = []
    for server in servers or []:
        sid = str(server.get("id") or server.get("name") or "")
        if not sid:
            skipped.append({"server_id": "", "reason": "missing_id"})
            continue
        if server.get("read_only") is not True:
            logger.warning("跳过非只读 MCP server %s（read_only 未显式设为 true）", sid)
            skipped.append({"server_id": sid, "reason": "not_read_only"})
            continue
        result = probe_cached(server, timeout_s, probe_fn=probe_fn)
        if not result.get("ok"):
            logger.warning("MCP server %s 工具发现失败，暂不注册：%s",
                           sid, result.get("error"))
            skipped.append({"server_id": sid, "reason": "probe_failed",
                            "error": str(result.get("error") or "")[:300],
                            "error_kind": result.get("error_kind")})
            continue
        for tool in result.get("tools") or []:
            if not isinstance(tool, dict):
                continue
            tname = str(tool.get("name") or "").strip()
            if not tname or "__" in tname:
                # 工具名里带 "__" 会破坏 mcp__<server>__<tool> 的解析；拒绝而非猜测。
                logger.warning("跳过 MCP 工具 %s/%s（名称含 __ 会与命名空间冲突）", sid, tname)
                skipped.append({"server_id": sid, "tool": tname, "reason": "ambiguous_name"})
                continue
            if tool.get("read_only") is False:
                # server 级已声明只读；工具级显式反悔时以更严格者为准。
                logger.warning("跳过 MCP 工具 %s/%s（工具级 read_only=false）", sid, tname)
                skipped.append({"server_id": sid, "tool": tname,
                                "reason": "tool_not_read_only"})
                continue
            name = mcp_tool_name(sid, tname)
            bindings[name] = MCPToolBinding(
                name=name, server_id=sid, tool_name=tname, server=server,
                input_schema=dict(tool.get("input_schema") or {}),
                description=str(tool.get("description") or ""),
                timeout_s=float(timeout_s),
            )
    return bindings, skipped


def build_mcp_tools(timeout_s: Optional[float] = None,
                    servers: Optional[list[dict[str, Any]]] = None,
                    probe_fn: Optional[Callable[..., dict[str, Any]]] = None
                    ) -> dict[str, MCPToolBinding]:
    """便捷入口：只返回可注册的工具绑定（跳过原因见 ``build_mcp_tools_report``）。"""
    bindings, _skipped = build_mcp_tools_report(timeout_s=timeout_s, servers=servers,
                                                probe_fn=probe_fn)
    return bindings


def discover_mcp_specs(servers: Optional[list[dict[str, Any]]] = None,
                       timeout_s: Optional[float] = None
                       ) -> dict[str, Any]:
    """供 planner/路由使用的外部工具规格（**不写 REGISTRY**，只读发现）。"""
    try:
        bindings = build_mcp_tools(timeout_s=timeout_s, servers=servers)
        return {name: binding.spec for name, binding in bindings.items()}
    except Exception as exc:  # pragma: no cover - 防御路径
        logger.warning("MCP 工具发现失败，本轮不注入外部工具：%s", exc)
        return {}


_warmup_lock = threading.Lock()
_warmup_started = False


def warm_up_async() -> bool:
    """启动时后台预热（daemon 线程）：主流水线绝不等 probe。

    返回是否**新启动**了预热；已有预热在跑或已经跑过 → False（幂等）。
    """
    global _warmup_started
    with _warmup_lock:
        if _warmup_started:
            return False
        _warmup_started = True

    def _run() -> None:
        try:
            register_mcp_tools()
        except Exception as exc:  # pragma: no cover - 预热失败不影响主链路
            logger.warning("MCP 工具预热失败（工具暂不可用）：%s", exc)

    threading.Thread(target=_run, name="mcp-warmup", daemon=True).start()
    return True


def unregister_mcp_tools(registry: Optional[dict[str, Any]] = None) -> int:
    """从 registry 移除所有外部工具（配置刷新/测试清理用）。"""
    if registry is None:
        from ...tools import REGISTRY as registry  # type: ignore[assignment]
    removed = 0
    for key in list(registry):
        if is_mcp_tool(key):
            del registry[key]
            removed += 1
    return removed


def register_mcp_tools(registry: Optional[dict[str, Any]] = None,
                       servers: Optional[list[dict[str, Any]]] = None,
                       timeout_s: Optional[float] = None,
                       probe_fn: Optional[Callable[..., dict[str, Any]]] = None
                       ) -> dict[str, list[str]]:
    """把外部只读工具注册进 ``registry``（默认内置 ``REGISTRY``）。

    返回 ``{server_id: [已注册工具名]}``；覆盖同名键是幂等的（重复注册安全）。
    非只读/探测失败的 server 跳过并 warning，绝不抛异常。
    """
    if registry is None:
        from ...tools import REGISTRY as registry  # type: ignore[assignment]
    bindings, skipped = build_mcp_tools_report(timeout_s=timeout_s, servers=servers,
                                               probe_fn=probe_fn)
    out: dict[str, list[str]] = {}
    for name, binding in bindings.items():
        registry[name] = binding
        out.setdefault(binding.server_id, []).append(name)
    for item in skipped:
        sid = str(item.get("server_id") or "")
        if sid:
            out.setdefault(sid, [])
    return out


def is_mcp_tool(name: str) -> bool:
    return str(name or "").startswith(NAMESPACE_PREFIX)


def mcp_tool_name(server_id: str, tool_name: str) -> str:
    """命名空间唯一构造点：``mcp__<server_id>__<tool_name>``。"""
    return f"{NAMESPACE_PREFIX}{server_id}__{tool_name}"


def resolve_mcp_binding_with_error(name: str) -> tuple[Optional[MCPToolBinding], str]:
    """按命名空间懒加载；返回 ``(binding, error_reason)``。

    失败原因优先取 server 自己的 probe 错误（如超时），其次才是“工具不存在”。
    """
    if not is_mcp_tool(name):
        return None, "not_mcp_tool"
    from ...tools import REGISTRY

    hit = REGISTRY.get(name)
    if isinstance(hit, MCPToolBinding):
        return hit, ""
    parts = name.split("__")
    if len(parts) < 3 or not parts[1]:
        return None, "命名空间格式应为 mcp__<server_id>__<tool>"
    sid = parts[1]
    tool_name = "__".join(parts[2:])
    try:
        servers = [s for s in load_enabled_servers()
                   if str(s.get("id") or s.get("name")) == sid]
        if not servers:
            return None, f"未找到已启用的 MCP server: {sid}"
        server = servers[0]
        if server.get("read_only") is not True:
            return None, f"MCP server {sid} 未声明 read_only=true，拒绝接入"
        timeout_s = float(getattr(_settings(), "mcp_client_timeout_s", 30.0) or 30.0)
        result = probe_cached(server, timeout_s)
        if not result.get("ok"):
            return None, f"server {sid} 探测失败：{result.get('error')}"
        register_mcp_tools(REGISTRY, servers=[server], timeout_s=timeout_s)
        hit = REGISTRY.get(name)
        if isinstance(hit, MCPToolBinding):
            return hit, ""
        return None, f"server {sid} 未暴露工具 {tool_name}"
    except Exception as exc:  # pragma: no cover - 防御路径
        logger.warning("MCP 工具懒注册失败 %s：%s", name, exc)
        return None, f"懒注册异常：{type(exc).__name__}: {exc}"


def resolve_mcp_binding(name: str) -> Optional[MCPToolBinding]:
    """兼容入口：只返回 binding（失败原因见 ``resolve_mcp_binding_with_error``）。"""
    binding, _error = resolve_mcp_binding_with_error(name)
    return binding
