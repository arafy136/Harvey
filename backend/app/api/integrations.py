"""Administrator-only integration configuration for local Harvey."""

from fastapi import APIRouter, Depends, HTTPException

from app.core.access import Permission
from app.core.permissions import require_permission
from app.schemas.integrations import (
    AssistantCalendarLinkRequest,
    CpanelMailConfigurationRequest,
)
from app.services.auth_service import SessionPrincipal
from app.services.integration_service import (
    configure_cpanel_mail,
    get_integration_statuses,
    mark_assistant_calendar_connected,
)


router = APIRouter(prefix="/api/integrations", tags=["integrations"])


@router.get("")
def list_integrations(
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    """Return safe connection status; credentials are never returned."""

    return get_integration_statuses()


@router.put("/cpanel-mail")
def connect_cpanel_mail(
    payload: CpanelMailConfigurationRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    """Validate and securely store local cPanel IMAP/SMTP access."""

    try:
        return configure_cpanel_mail(
            account_email=payload.account_email,
            imap_host=payload.imap_host,
            imap_port=payload.imap_port,
            smtp_host=payload.smtp_host,
            smtp_port=payload.smtp_port,
            password=payload.password.get_secret_value(),
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.put("/google-calendar/assistant")
def connect_assistant_calendar(
    payload: AssistantCalendarLinkRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    """Record the Google Calendar account available through Harvey's assistant."""

    try:
        return mark_assistant_calendar_connected(payload.account_email)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
