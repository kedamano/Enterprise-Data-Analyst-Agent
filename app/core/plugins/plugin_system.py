"""Plugin system — manifests, registry and a small PluginContext API.

Inspired by Alma's ``docs/plugin-system-design.md``. A plugin is described by
a ``manifest.json``-shaped record (id, name, version, type, entry, permissions,
config). Built-in plugins cover the common analyst extensions; local plugins
can be installed from a manifest, enabled/disabled, and invoked through a
narrow, non-arbitrary execution path.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import atomic_write_json, now

_DEFAULT_PATH = Path("data") / "plugins" / "plugins.json"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")
_TYPES = ("datasource", "skill", "semantic", "chart", "tool")


class PluginManifest(BaseModel):
    id: str
    name: str
    version: str = "0.1.0"
    description: str = ""
    author: str = ""
    type: str = "skill"
    entry: str = ""
    permissions: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = False
    source: str = "local"  # builtin | local
    path: str = ""
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)


@dataclass
class PluginContext:
    plugin_id: str
    config: dict[str, Any] = field(default_factory=dict)
    permissions: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)

    def log(self, message: str) -> None:
        self.logs.append(str(message)[:500])

    def capabilities(self) -> dict[str, Any]:
        return {
            "plugin_id": self.plugin_id,
            "permissions": list(self.permissions),
            "config_keys": sorted(self.config.keys()),
        }


def _builtin_plugins() -> list[PluginManifest]:
    return [
        PluginManifest(
            id="sqlite-connector",
            name="SQLite 连接器",
            version="1.0.0",
            description="内置 SQLite 数据源连接器，支持只读查询与 schema 探查。",
            author="Enterprise Data Analyst",
            type="datasource",
            entry="builtin:sqlite",
            permissions=["datasource:read"],
            enabled=True,
            source="builtin",
        ),
        PluginManifest(
            id="diagnostic-skill",
            name="诊断分析 Skill",
            version="1.0.0",
            description="把业务问题拆成指标异常、维度下钻、原因假设三步诊断清单。",
            author="Enterprise Data Analyst",
            type="skill",
            entry="builtin:diagnostic",
            permissions=["analysis:read"],
            enabled=True,
            source="builtin",
        ),
        PluginManifest(
            id="forecast-skill",
            name="预测分析 Skill",
            version="1.0.0",
            description="提供趋势外推、季节性检查与置信区间提示。",
            author="Enterprise Data Analyst",
            type="skill",
            entry="builtin:forecast",
            permissions=["analysis:read"],
            enabled=True,
            source="builtin",
        ),
        PluginManifest(
            id="echarts-pack",
            name="ECharts 图表包",
            version="1.0.0",
            description="交互式图表渲染模板与图表类型映射。",
            author="Enterprise Data Analyst",
            type="chart",
            entry="builtin:echarts",
            permissions=["render:chart"],
            enabled=True,
            source="builtin",
        ),
        PluginManifest(
            id="semantic-pack",
            name="行业口径包",
            version="1.0.0",
            description="示例行业指标口径与同义词包，可被语义层加载。",
            author="Enterprise Data Analyst",
            type="semantic",
            entry="builtin:semantic",
            permissions=["semantic:read"],
            enabled=True,
            source="builtin",
        ),
    ]


class PluginStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._lock = threading.RLock()

    def _load_state(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"plugins": [], "overrides": {}}
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                return {"plugins": [], "overrides": {}}
            data = json.loads(raw)
            if isinstance(data, list):
                return {"plugins": data, "overrides": {}}
            return {
                "plugins": list(data.get("plugins") or []),
                "overrides": dict(data.get("overrides") or {}),
            }
        except Exception:
            return {"plugins": [], "overrides": {}}

    def _save_state(self, state: dict[str, Any]) -> None:
        atomic_write_json(self.path, {"version": 1, **state})

    def list_plugins(self) -> list[PluginManifest]:
        with self._lock:
            state = self._load_state()
            overrides = state.get("overrides") or {}
            builtins = _builtin_plugins()
            for p in builtins:
                if p.id in overrides:
                    p.enabled = bool(overrides[p.id])
            local: list[PluginManifest] = []
            for raw in state.get("plugins") or []:
                try:
                    local.append(PluginManifest.model_validate(raw))
                except Exception:
                    continue
            return [*builtins, *local]

    def get_plugin(self, plugin_id: str) -> Optional[PluginManifest]:
        for p in self.list_plugins():
            if p.id == plugin_id:
                return p
        return None

    def install_plugin(self, data: dict[str, Any]) -> PluginManifest:
        manifest = PluginManifest.model_validate(data)
        manifest.id = (manifest.id or "").strip().lower()
        manifest.name = (manifest.name or "").strip()
        manifest.type = (manifest.type or "").strip().lower()
        if not _ID_RE.match(manifest.id):
            raise ValueError("plugin id must match [a-z0-9][a-z0-9_-]{1,40}")
        if not manifest.name:
            raise ValueError("plugin name is required")
        if manifest.type not in _TYPES:
            raise ValueError(f"plugin type must be one of {', '.join(_TYPES)}")
        if not manifest.entry:
            raise ValueError("plugin entry is required")
        if any(p.id == manifest.id for p in _builtin_plugins()):
            raise ValueError("cannot override a built-in plugin id")
        manifest.source = "local"
        manifest.created_at = now()
        manifest.updated_at = now()
        with self._lock:
            state = self._load_state()
            plugins = [p for p in state.get("plugins") or [] if p.get("id") != manifest.id]
            plugins.append(manifest.model_dump())
            state["plugins"] = plugins
            self._save_state(state)
        return manifest

    def set_enabled(self, plugin_id: str, enabled: bool) -> Optional[PluginManifest]:
        with self._lock:
            state = self._load_state()
            if any(p.id == plugin_id for p in _builtin_plugins()):
                state.setdefault("overrides", {})[plugin_id] = bool(enabled)
                self._save_state(state)
                return self.get_plugin(plugin_id)
            for p in state.get("plugins") or []:
                if p.get("id") == plugin_id:
                    p["enabled"] = bool(enabled)
                    p["updated_at"] = now()
                    self._save_state(state)
                    return self.get_plugin(plugin_id)
            return None

    def uninstall_plugin(self, plugin_id: str) -> bool:
        if any(p.id == plugin_id for p in _builtin_plugins()):
            return False
        with self._lock:
            state = self._load_state()
            before = len(state.get("plugins") or [])
            state["plugins"] = [p for p in state.get("plugins") or [] if p.get("id") != plugin_id]
            if len(state["plugins"]) == before:
                return False
            self._save_state(state)
            return True

    def context_for(self, plugin_id: str) -> Optional[PluginContext]:
        plugin = self.get_plugin(plugin_id)
        if plugin is None:
            return None
        return PluginContext(
            plugin_id=plugin.id,
            config=dict(plugin.config),
            permissions=list(plugin.permissions),
        )

    def invoke(self, plugin_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        plugin = self.get_plugin(plugin_id)
        if plugin is None:
            raise ValueError("plugin not found")
        if not plugin.enabled:
            raise ValueError("plugin is disabled")
        payload = payload or {}
        ctx = self.context_for(plugin_id)
        assert ctx is not None
        ctx.log("invoke")
        if plugin.id == "diagnostic-skill":
            question = str(payload.get("question") or payload.get("goal") or "业务指标异常").strip()
            result = {
                "plugin": plugin.id,
                "type": plugin.type,
                "result": {
                    "question": question,
                    "steps": [
                        "确认指标口径与对比基准（同比/环比/目标）",
                        "按区域、渠道、客户等维度下钻定位异常贡献",
                        "提出 2–3 个原因假设并用数据验证",
                    ],
                },
                "context": ctx.capabilities(),
            }
        elif plugin.id == "forecast-skill":
            result = {
                "plugin": plugin.id,
                "type": plugin.type,
                "result": {
                    "steps": [
                        "检查历史序列长度与缺失值",
                        "识别趋势与季节性",
                        "输出点预测与置信区间，并标注假设",
                    ]
                },
                "context": ctx.capabilities(),
            }
        else:
            result = {
                "plugin": plugin.id,
                "type": plugin.type,
                "result": {"note": "该插件已启用；执行由对应运行时或外部连接器负责。"},
                "context": ctx.capabilities(),
            }
        self._record("✓", plugin.id)
        return result

    def _record(self, mark: str, plugin_id: str) -> None:
        try:
            from ..rearview.ledger import get_service as get_rearview

            get_rearview().record(chain=["turn", "task", "plugin"], mark=mark, kind="plugin", thread_id=plugin_id)
        except Exception:
            pass


_service: Optional[PluginStore] = None
_service_lock = threading.Lock()


def get_service() -> PluginStore:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = PluginStore()
    return _service


def set_service(service: Optional[PluginStore]) -> None:
    global _service
    _service = service


__all__ = [
    "PluginContext",
    "PluginManifest",
    "PluginStore",
    "get_service",
    "set_service",
]
