"""Central FastAPI authorization checks for Harvey capabilities."""

from fastapi import Depends, HTTPException, status

from app.core.access import Permission, role_has_permission
from app.core.authentication import get_current_principal
from app.services.auth_service import SessionPrincipal


def require_permission(permission: Permission):
    """Create a route dependency that grants access only to allowed roles."""

    def permission_dependency(
        principal: SessionPrincipal = Depends(get_current_principal),
    ) -> SessionPrincipal:
        if not role_has_permission(principal.user.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return principal

    return permission_dependency
