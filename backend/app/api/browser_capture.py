"""Authenticated access to explicitly shared browser page details."""

from fastapi import APIRouter, Depends
from app.core.access import Permission
from app.core.permissions import require_permission
from app.services.browser_capture import clear_capture, get_capture
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/browser-capture", tags=["browser capture"])


@router.get("")
def browser_capture(_: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA))):
    return {"capture": get_capture()}


@router.delete("")
def discard_browser_capture(_: SessionPrincipal = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA))):
    clear_capture()
    return {"cleared": True}
