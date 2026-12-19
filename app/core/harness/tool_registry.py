"""TOOLREG/01：声明式通用工具注册表（借鉴 learn-claude-code s02_tool_use）。

借鉴点：agent 循环不变，只有"工具注册与派发"增长。s02 用 ``TOOL_HANDLERS``
字典把工具名映射到实现；本仓库已把这件事做得很完整（``TOOL_SPECS`` 声明契约 +
``REGISTRY`` 绑定实现 + ``execute_tool`` 统一门禁）。**缺口**是：加一个工具要同时改
三处（spec / REGISTRY / routing），且三者靠字符串名字对齐，容易漂移。

本模块提供**声明式绑定层**：一个 ``@register_tool`` 装饰器把「spec + 实现 + 可规划性」
一次声明，自动写进权威表。让"加工具"从改三处降为加一行，且杜绝 spec/实现名字漂移。

设计约束：
- **增量不破坏**：现有 ``TOOL_SPECS`` / ``REGISTRY`` / ``execute_tool`` 全部保留为唯一权威；
  本层只是往里写的**便捷入口**。已用 spec 显式声明的工具不受影响（不覆盖）。
- **fail-closed on duplicate**：重复注册同名工具直接抛错（防静默覆盖，注册期即暴露）。
- **零跨请求状态**：注册表是部署期静态结构，不是运行时可变业务状态。
- **不 import 领域执行模块**：只依赖 ``specs``（纯声明），避免 harness 层反向依赖领域。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

logger = logging.getLogger("da.harness.tool_registry")


class ToolRegistrationError(RuntimeError):
    """工具注册冲突（重名 / 非法 spec）。注册期即暴露，绝不静默覆盖。"""


def _coerce_spec(spec: "ToolSpec | dict[str, Any]") -> ToolSpec:
    from ..tools.specs import ToolSpec

    if isinstance(spec, ToolSpec):
        return spec
    if isinstance(spec, dict):
        return ToolSpec(**spec)
    raise ToolRegistrationError(f"spec 必须是 ToolSpec 或 dict，得到 {type(spec).__name__}")


def register_tool(
    spec: "ToolSpec | dict[str, Any]",
    handler: Optional[Callable[..., Any]] = None,
    *,
    plannable: bool = True,
) -> Callable[..., Any]:
    """声明式注册一个工具：写 spec + 绑定实现 + 声明可规划性。

    两种用法：

    1. 装饰器（推荐）::

        @register_tool(ToolSpec(name="x", ...))
        def x(params): ...

    2. 直接调用（实现已存在于别处）::

        register_tool(ToolSpec(name="x", ...), handler=existing_fn)

    ``plannable=False`` 等价于把工具加进 ``NOT_PLANNABLE_TOOLS``（如 generate_report，
    不能作为计划步骤，但直接调用可用）。

    重名注册抛 :class:`ToolRegistrationError`（fail-closed，防静默覆盖权威表）。
    返回原 handler（装饰器语义不变）。
    """
    tool_spec = _coerce_spec(spec)

    # 名称校验在外层立即执行，保证重名冲突在注册调用时就抛（而非延迟到闭包）
    _name = tool_spec.name
    if not _name:
        raise ToolRegistrationError("工具 spec.name 不能为空")
    # 延迟 import：specs 可能还在半初始化（见模块 docstring 的环约束）
    from ..tools.specs import TOOL_SPECS

    if _name in TOOL_SPECS:
        raise ToolRegistrationError(f"工具 {_name} 已注册（spec 冲突），拒绝覆盖")

    def _do_register(fn: Callable[..., Any]) -> Callable[..., Any]:
        name = _name

        TOOL_SPECS[name] = tool_spec
        if not plannable:
            from ..tools import specs as _specs
            # 直接扩展权威 frozenset（模块级 global 重绑）。routing / executor 都在调用期
            # 读 specs.NOT_PLANNABLE_TOOLS，重绑后立即生效，杜绝两套真值漂移。
            _specs.NOT_PLANNABLE_TOOLS = _specs.NOT_PLANNABLE_TOOLS | {name}

        # 把 spec 挂到 handler 上（与 _spec_for 的 is_external 分支对齐），便于追溯
        try:
            setattr(fn, "tool_spec", tool_spec)
        except Exception:
            pass
        _bind_handler(name, fn)
        logger.info("已注册工具 %s（plannable=%s）", name, plannable)
        return fn

    if handler is None:
        # 装饰器用法：返回注册器，等 Python 把被装饰函数传入
        return _do_register
    return _do_register(handler)


# 名字 → 实现 的旁路绑定表。execute_tool 读 REGISTRY（领域层）；本表由领域层在
# 启动时合并进 REGISTRY（见 sync_bindings_into），harness 层不反向依赖领域实现。
_BINDINGS: dict[str, Callable[..., Any]] = {}


def _bind_handler(name: str, handler: Callable[..., Any]) -> None:
    _BINDINGS[name] = handler


def plannable_exclusions() -> frozenset[str]:
    """全部不可规划工具名（读权威 frozenset，含运行期追加）。"""
    from ..tools import specs as _specs
    return _specs.NOT_PLANNABLE_TOOLS


def sync_bindings_into(registry: dict[str, Any]) -> int:
    """把本层累积的 handler 绑定合并进领域 REGISTRY（幂等）。返回合并条数。

    领域层（tools/__init__.py）在 import 末尾调用一次；已有名字不覆盖（REGISTRY 权威）。

    由 ``tool_registry_extensions_enabled`` 门禁：默认关时扩展注册（``@register_tool``）
    只声明、不进入可执行 REGISTRY，现网行为 100% 不变；开启后才把扩展 handler 接入运行期。
    内置工具不受此开关影响（它们本就在 REGISTRY 里，不靠本层合并）。

    细粒度门控（DATAPREP/01、PARSESTRUCT/01）：扩展工具还有自己的开关。
    只有「全局扩展开 AND 该工具自身开关开」才合入 REGISTRY，避免配置有、能力没接。
    """
    from ...config import get_settings

    # 自愈：若 _BINDINGS 为空，说明领域层 tools/__init__.py 尚未执行 register()
    # （例如测试直接 import harness）。延迟触发扩展注册，保证两个入口都可用。
    if not _BINDINGS:
        try:
            from ..tools import data_prep_tool, parse_structured_tool

            data_prep_tool.register()
            parse_structured_tool.register()
        except Exception:
            pass  # 注册失败绝不破坏已有 REGISTRY；由后续显式调用兜底

    settings = get_settings()
    if not getattr(settings, "tool_registry_extensions_enabled", False):
        return 0

    n = 0
    for name, fn in _BINDINGS.items():
        # 扩展工具按名读自己的细粒度开关；未知扩展默认开（保持既有行为）。
        _own_switch = {
            "data_prep": getattr(settings, "data_prep_enabled", False),
            "parse_semi_structured": getattr(settings, "parse_semi_structured_enabled", False),
        }.get(name, True)
        if not _own_switch:
            continue
        if name not in registry:
            registry[name] = fn
            n += 1
    return n


def list_tools() -> list[dict[str, Any]]:
    """列出全部已注册工具（name/description/permission/plannable）。"""
    from ..tools.specs import TOOL_SPECS, ToolPermission

    excl = plannable_exclusions()
    return [
        {
            "name": s.name,
            "description": s.description,
            "permission": s.permission.value if isinstance(s.permission, ToolPermission) else str(s.permission),
            "plannable": s.name not in excl,
        }
        for s in TOOL_SPECS.values()
    ]


def __getattr__(name: str) -> Any:
    """PEP 562 惰性导出：保持旧 import 路径兼容且不触发循环 import。

    本模块已改为内部延迟 import ``tools.specs``（打破 harness ↔ tools 循环依赖），
    但仍有历史调用点从本模块直接取 ``TOOL_SPECS`` / ``ToolPermission`` / ``ToolSpec``。
    这里惰性转发，避免 ``from ...core.harness.tool_registry import TOOL_SPECS`` 抛
    ``ImportError``。
    """
    if name in ("TOOL_SPECS", "ToolPermission", "ToolSpec"):
        from ..tools import specs as _s
        return getattr(_s, name)
    raise AttributeError(name)
