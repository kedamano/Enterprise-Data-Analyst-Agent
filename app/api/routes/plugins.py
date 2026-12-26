"""Plugin API — manifests, enable/disable and narrow invocation."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.plugins.plugin_system import get_service

router = APIRouter(prefix="/plugins", tags=["plugins"])


class PluginInstall(BaseModel):
    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    version: str = "0.1.0"
    description: str = ""
    author: str = ""
    type: str = "skill"
    entry: str = Field(..., min_length=1)
    permissions: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = False
    signature: str = ""


class PluginToggle(BaseModel):
    enabled: bool


class PluginInvoke(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


@router.get("")
def list_plugins():
    return {"plugins": [p.model_dump() for p in get_service().list_plugins()]}


@router.post("", status_code=201)
def install_plugin(body: PluginInstall):
    try:
        plugin = get_service().install_plugin(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"plugin": plugin.model_dump()}


@router.get("/{plugin_id}")
def get_plugin(plugin_id: str):
    plugin = get_service().get_plugin(plugin_id)
    if plugin is None:
        raise HTTPException(status_code=404, detail="plugin not found")
    return {"plugin": plugin.model_dump()}


@router.patch("/{plugin_id}")
def toggle_plugin(plugin_id: str, body: PluginToggle):
    plugin = get_service().set_enabled(plugin_id, body.enabled)
    if plugin is None:
        raise HTTPException(status_code=404, detail="plugin not found")
    return {"plugin": plugin.model_dump()}


@router.delete("/{plugin_id}")
def uninstall_plugin(plugin_id: str):
    if not get_service().uninstall_plugin(plugin_id):
        raise HTTPException(status_code=404, detail="plugin not found or built-in")
    return {"ok": True}


@router.post("/{plugin_id}/invoke")
def invoke_plugin(plugin_id: str, body: PluginInvoke | None = None):
    try:
        return get_service().invoke(plugin_id, body.payload if body else {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
