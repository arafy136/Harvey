"""Authenticated, draft-only outreach approval API."""

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.access import Permission
from app.core.permissions import require_permission
from app.schemas.outreach import OutreachDraftCreateRequest, OutreachReviewRequest
from app.services.auth_service import SessionPrincipal
from app.services.outreach_service import (
    create_outreach_draft,
    get_outreach_draft,
    list_outreach_drafts,
    review_outreach_draft,
    submit_outreach_draft,
)
from app.services.integration_service import deliver_approved_draft


router = APIRouter(prefix="/api/outreach", tags=["outreach approval"])


def _raise_outreach_error(error: ValueError) -> None:
    message = str(error)
    if "does not exist" in message:
        status_code = status.HTTP_404_NOT_FOUND
    elif "already" in message:
        status_code = status.HTTP_409_CONFLICT
    else:
        status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    raise HTTPException(status_code=status_code, detail=message) from None


@router.get("/drafts")
def list_drafts(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=100),
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> list[dict]:
    """List saved messages and their current internal approval state."""

    try:
        return list_outreach_drafts(status_filter, limit)
    except ValueError as error:
        _raise_outreach_error(error)


@router.post("/drafts", status_code=status.HTTP_201_CREATED)
def create_draft(
    payload: OutreachDraftCreateRequest,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Save a local message draft.  It is not sent by this endpoint."""

    try:
        return create_outreach_draft(
            **payload.model_dump(), created_by_user_id=principal.user.id
        )
    except ValueError as error:
        _raise_outreach_error(error)


@router.get("/drafts/{draft_id}")
def get_draft(
    draft_id: int,
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    """Read one draft and its append-only approval history."""

    try:
        return get_outreach_draft(draft_id)
    except ValueError as error:
        _raise_outreach_error(error)


@router.post("/drafts/{draft_id}/submit")
def submit_draft(
    draft_id: int,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Submit a safe, verified draft for an administrator's review."""

    try:
        return submit_outreach_draft(draft_id, principal.user.id)
    except ValueError as error:
        _raise_outreach_error(error)


@router.post("/drafts/{draft_id}/review")
def review_draft(
    draft_id: int,
    payload: OutreachReviewRequest,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.APPROVE_OUTREACH)
    ),
) -> dict:
    """Approve or reject a draft. Approval does not send anything."""

    try:
        return review_outreach_draft(
            draft_id,
            payload.decision,
            principal.user.id,
            payload.note,
        )
    except ValueError as error:
        _raise_outreach_error(error)


@router.post("/drafts/{draft_id}/deliver")
def deliver_draft(
    draft_id: int,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.APPROVE_OUTREACH)
    ),
) -> dict:
    """Deliver one approved draft via configured cPanel SMTP."""

    try:
        return deliver_approved_draft(draft_id, principal.user.id)
    except ValueError as error:
        _raise_outreach_error(error)
