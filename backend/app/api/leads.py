"""Authenticated endpoints for Harvey's warm and cold lead intelligence."""

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.access import Permission
from app.core.permissions import require_permission
from app.schemas.business import (
    FreelancerConnectRequest,
    FreelancerSearchRequest,
    LeadContactCandidateRequest,
    LeadSignalCreateRequest,
    LeadSourceSetupRequest,
)
from app.services.auth_service import SessionPrincipal
from app.services.lead_engine_service import (
    LeadEngineError,
    add_lead_contact_candidate,
    audit_signal_website,
    configure_lead_source,
    create_lead_signal,
    get_lead_signal,
    get_lead_source_setup,
    list_lead_signals,
    list_lead_sources,
)


router = APIRouter(prefix="/api/leads", tags=["lead intelligence"])


def _raise_lead_error(error):
    message = str(error)
    code = status.HTTP_404_NOT_FOUND if "does not exist" in message else status.HTTP_422_UNPROCESSABLE_ENTITY
    raise HTTPException(status_code=code, detail=message) from None


@router.get("/freelancer/status")
def freelancer_status(_: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS))) -> dict:
    from app.services.freelancer_search import configured
    return {"configured": configured()}


@router.put("/freelancer/connection")
def freelancer_connect(payload: FreelancerConnectRequest, _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS))) -> dict:
    from app.services.freelancer_search import connect
    try:
        connect(payload.access_token.get_secret_value())
        return {"connected": True}
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.post("/freelancer/search")
def freelancer_search(payload: FreelancerSearchRequest, _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS))) -> dict:
    from app.services.freelancer_search import search
    try:
        return {"projects": search(payload.query)}
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.post("/freelancer/search-and-save")
def freelancer_search_and_save(payload: FreelancerSearchRequest, principal: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS))) -> dict:
    from app.services.freelancer_ingestion import search_and_save
    try:
        return search_and_save(payload.query, principal.user.id)
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.get("/sources")
def sources(
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> list[dict]:
    return list_lead_sources()


@router.get("/sources/{source_key}/setup")
def source_setup(
    source_key: str,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    try:
        return get_lead_source_setup(source_key)
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.put("/sources/{source_key}/setup")
def save_source_setup(
    source_key: str,
    payload: LeadSourceSetupRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    try:
        return configure_lead_source(
            source_key=source_key,
            client_id=payload.client_id,
            client_secret=payload.client_secret.get_secret_value(),
            redirect_uri=payload.redirect_uri,
        )
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.get("")
def signals(
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> list[dict]:
    return list_lead_signals()


@router.post("", status_code=status.HTTP_201_CREATED)
def create_signal(
    payload: LeadSignalCreateRequest,
    principal: SessionPrincipal = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA)),
) -> dict:
    try:
        return create_lead_signal(**payload.model_dump(), created_by_user_id=principal.user.id)
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.get("/{signal_id}")
def signal(
    signal_id: int,
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    try:
        return get_lead_signal(signal_id)
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.post("/{signal_id}/website-audit")
def website_audit(
    signal_id: int,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_AUTOMATIONS)),
) -> dict:
    try:
        return audit_signal_website(signal_id)
    except LeadEngineError as error:
        _raise_lead_error(error)


@router.post("/{signal_id}/contacts", status_code=status.HTTP_201_CREATED)
def contact_candidate(
    signal_id: int,
    payload: LeadContactCandidateRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA)),
) -> dict:
    try:
        return add_lead_contact_candidate(signal_id, **payload.model_dump())
    except LeadEngineError as error:
        _raise_lead_error(error)
