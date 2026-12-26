"""Lightweight RBAC / tenant helpers for Alma-style features."""
from __future__ import annotations

from typing import Optional

from ..security.auth import Principal, audit, current_principal

_ADMIN_ROLES = {"admin", "owner"}
_EDITOR_ROLES = {"admin", "owner", "editor"}


def tenant_of(principal: Optional[Principal] = None) -> str:
    p = principal or current_principal()
    return str(getattr(p, "tenant", "") or "default")


def is_admin(principal: Optional[Principal] = None) -> bool:
    p = principal or current_principal()
    if getattr(p, "is_anonymous", False):
        return True
    return bool(set(getattr(p, "roles", []) or []) & _ADMIN_ROLES)


def has_role(principal: Optional[Principal], *roles: str) -> bool:
    p = principal or current_principal()
    if getattr(p, "is_anonymous", False) or is_admin(p):
        return True
    return bool(set(getattr(p, "roles", []) or []) & set(roles))


def require_role(principal: Optional[Principal], *roles: str, action: str = "") -> None:
    p = principal or current_principal()
    if has_role(p, *roles):
        return
    audit(p, action or "rbac", "DENY", f"requires one of {roles}")
    raise PermissionError(f"需要角色：{' / '.join(roles)}")


def require_editor(principal: Optional[Principal], action: str = "") -> None:
    require_role(principal, *_EDITOR_ROLES, action=action)


def require_admin(principal: Optional[Principal], action: str = "") -> None:
    require_role(principal, *_ADMIN_ROLES, action=action)


def require_tenant(principal: Optional[Principal], tenant: str) -> None:
    p = principal or current_principal()
    if is_admin(p):
        return
    if tenant_of(p) != (tenant or "default"):
        audit(p, "tenant", "DENY", f"tenant mismatch: {tenant}")
        raise PermissionError("无权访问其他租户的数据")


def scope_tenant(principal: Optional[Principal] = None) -> Optional[str]:
    """Tenant filter for list queries. Admins/anonymous see everything."""
    p = principal or current_principal()
    if is_admin(p):
        return None
    return tenant_of(p)


def audit_action(principal: Optional[Principal], action: str, decision: str = "ALLOW", reason: str = "") -> None:
    audit(principal or current_principal(), action, decision, reason)


__all__ = [
    "audit_action",
    "has_role",
    "is_admin",
    "require_admin",
    "require_editor",
    "require_role",
    "require_tenant",
    "scope_tenant",
    "tenant_of",
]
