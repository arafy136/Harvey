"""Authenticated read-only endpoint for the Harvey operations overview."""

from fastapi import APIRouter, Depends

from app.core.access import Permission
from app.core.permissions import require_permission
from app.services.auth_service import SessionPrincipal
from app.services.dashboard_service import get_dashboard_summary


router = APIRouter(prefix="/api/dashboard", tags=["operations dashboard"])


@router.get("/summary")
def get_operations_summary(
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    """Show the current Nova Tek operating pulse without changing data."""

    return get_dashboard_summary()


@router.get("/command-center")
def get_command_center_view(
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    """Live, counted figures for the Mission control command center."""

    from app.services.command_center_service import get_command_center

    return get_command_center()
