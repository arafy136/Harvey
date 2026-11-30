"""Authenticated API for client-onboarding delivery management."""

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.access import Permission
from app.core.permissions import require_permission
from app.schemas.onboarding import (
    OnboardingCreateRequest,
    OnboardingTaskCreateRequest,
    OnboardingTaskStatusRequest,
)
from app.services.auth_service import SessionPrincipal
from app.services.onboarding_service import (
    create_onboarding,
    create_onboarding_task,
    get_onboarding,
    list_onboardings,
    update_task_status,
)


router = APIRouter(prefix="/api/onboardings", tags=["client onboarding"])


def _raise_onboarding_error(error):
    message = str(error)
    if "does not exist" in message:
        status_code = status.HTTP_404_NOT_FOUND
    elif "already exists" in message:
        status_code = status.HTTP_409_CONFLICT
    else:
        status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    raise HTTPException(status_code=status_code, detail=message) from None


@router.get("")
def list_client_onboardings(
    status_filter: str | None = Query(default=None, alias="status"),
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """List internal client projects and their task progress."""

    try:
        return list_onboardings(status_filter)
    except ValueError as error:
        _raise_onboarding_error(error)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_client_onboarding(
    payload: OnboardingCreateRequest,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Open a delivery onboarding project, owned by its authenticated creator."""

    try:
        return create_onboarding(
            **payload.model_dump(),
            owner_user_id=principal.user.id,
        )
    except ValueError as error:
        _raise_onboarding_error(error)


@router.get("/{onboarding_id}")
def get_client_onboarding(
    onboarding_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> dict:
    """Return an onboarding project and its delivery tasks."""

    try:
        return get_onboarding(onboarding_id)
    except ValueError as error:
        _raise_onboarding_error(error)


@router.post("/{onboarding_id}/tasks", status_code=status.HTTP_201_CREATED)
def create_client_onboarding_task(
    onboarding_id: int,
    payload: OnboardingTaskCreateRequest,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Add an onboarding task and assign the authenticated operator by default."""

    try:
        return create_onboarding_task(
            onboarding_id,
            **payload.model_dump(),
            assignee_user_id=principal.user.id,
        )
    except ValueError as error:
        _raise_onboarding_error(error)


@router.patch("/tasks/{task_id}")
def set_client_onboarding_task_status(
    task_id: int,
    payload: OnboardingTaskStatusRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Update the delivery state of one onboarding task."""

    try:
        return update_task_status(task_id, payload.status)
    except ValueError as error:
        _raise_onboarding_error(error)
