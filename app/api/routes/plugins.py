"""Plugin API — manifests, enable/disable and narrow invocation."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...core.alma.rbac import audit_action, require_editor, scope_tenant, tenant_of
from ...core.plugins.plugin_system import get_service
from ...core.security.auth import Principal, current_principal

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
def list_plugins(principal: Principal = Depends(current_principal)):
    return {"plugins": [p.model_dump() for p in get_service().list_plugins(tenant=scope_tenant(principal))]}


@router.post("", status_code=201)
def install_plugin(body: PluginInstall, principal: Principal = Depends(current_principal)):
    require_editor(principal, "plugins.install")
    try:
        plugin = get_service().install_plugin(body.model_dump(), tenant=tenant_of(principal))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "plugins.install", "ALLOW", plugin.id)
    return {"plugin": plugin.model_dump()}


@router.get("/{plugin_id}")
def get_plugin(plugin_id: str, principal: Principal = Depends(current_principal)):
    plugin = get_service().get_plugin(plugin_id, tenant=scope_tenant(principal))
    if plugin is None:
        raise HTTPException(status_code=404, detail="plugin not found")
    return {"plugin": plugin.model_dump()}


@router.patch("/{plugin_id}")
def toggle_plugin(plugin_id: str, body: PluginToggle, principal: Principal = Depends(current_principal)):
    require_editor(principal, "plugins.toggle")
    svc = get_service()
    if svc.get_plugin(plugin_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="plugin not found")
    plugin = svc.set_enabled(plugin_id, body.enabled)
    if plugin is None:
        raise HTTPException(status_code=404, detail="plugin not found")
    audit_action(principal, "plugins.toggle", "ALLOW", plugin_id)
    return {"plugin": plugin.model_dump()}


@router.delete("/{plugin_id}")
def uninstall_plugin(plugin_id: str, principal: Principal = Depends(current_principal)):
    require_editor(principal, "plugins.uninstall")
    svc = get_service()
    if svc.get_plugin(plugin_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="plugin not found or built-in")
    if not svc.uninstall_plugin(plugin_id):
        raise HTTPException(status_code=404, detail="plugin not found or built-in")
    audit_action(principal, "plugins.uninstall", "ALLOW", plugin_id)
    return {"ok": True}


@router.post("/{plugin_id}/invoke")
def invoke_plugin(plugin_id: str, body: PluginInvoke | None = None, principal: Principal = Depends(current_principal)):
    require_editor(principal, "plugins.invoke")
    svc = get_service()
    if svc.get_plugin(plugin_id, tenant=scope_tenant(principal)) is None:
        raise HTTPException(status_code=404, detail="plugin not found")
    try:
        result = svc.invoke(plugin_id, body.payload if body else {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(principal, "plugins.invoke", "ALLOW", plugin_id)
    return result
