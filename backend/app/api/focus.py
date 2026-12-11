"""Focus mode: which services are switched off for now and which pages the sidebar shows."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core import focus
from app.core.access import Permission
from app.core.permissions import require_permission
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/focus", tags=["focus"])


class FocusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    switched_off: list[str] | None = Field(default=None, max_length=20)
    visible_pages: list[str] | None = Field(default=None, max_length=40)


@router.get("")
def read_focus(_: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA))) -> dict:
    return {**focus.settings(), "services": sorted(focus.SERVICES)}


@router.put("")
def change_focus(payload: FocusIn,
                 _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS))) -> dict:
    try:
        return focus.update(payload.switched_off, payload.visible_pages)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from None
