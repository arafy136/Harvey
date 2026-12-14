"""Authenticated Mission Control endpoints for Harvey's outcome-driven work."""

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.access import Permission
from app.core.permissions import require_permission
from app.schemas.business import MissionCreateRequest, OperatingContextRequest
from app.services.auth_service import SessionPrincipal
from app.services.mission_service import (
    create_mission,
    get_mission,
    get_mission_control,
    freelancer_mission_request,
    list_missions,
    run_mission,
    update_operating_context,
)


router = APIRouter(prefix="/api/missions", tags=["mission control"])


def _mission_error(error):
    message = str(error)
    code = status.HTTP_404_NOT_FOUND if "does not exist" in message else status.HTTP_422_UNPROCESSABLE_ENTITY
    raise HTTPException(status_code=code, detail=message) from None


@router.get("/control")
def mission_control(
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    return get_mission_control()


@router.get("")
def missions(
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> list[dict]:
    return list_missions()


@router.get("/{mission_id}")
def mission(
    mission_id: int,
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    try:
        return get_mission(mission_id)
    except ValueError as error:
        _mission_error(error)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_outcome_mission(
    payload: MissionCreateRequest,
    principal: SessionPrincipal = Depends(require_permission(Permission.MANAGE_AUTOMATIONS)),
) -> dict:
    try:
        mission = create_mission(**payload.model_dump(), created_by_user_id=principal.user.id)
        # every mission runs at once: a Freelancer search directly, anything else through the AI team
        return run_mission(mission["id"], actor_id=principal.user.id)
    except ValueError as error:
        _mission_error(error)


@router.post("/{mission_id}/run")
def run_outcome_mission(
    mission_id: int,
    principal: SessionPrincipal = Depends(require_permission(Permission.MANAGE_AUTOMATIONS)),
) -> dict:
    try:
        return run_mission(mission_id, actor_id=principal.user.id)
    except ValueError as error:
        _mission_error(error)


@router.put("/context")
def save_operating_context(
    payload: OperatingContextRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_AUTOMATIONS)),
) -> dict:
    try:
        return update_operating_context(**payload.model_dump())
    except ValueError as error:
        _mission_error(error)
