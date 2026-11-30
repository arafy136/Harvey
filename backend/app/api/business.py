"""Authenticated API for Harvey's existing business-development workflows."""

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.access import Permission
from app.core.permissions import require_permission
from app.schemas.business import (
    CompanyCreateRequest,
    LeadScoreRequest,
    OutreachEligibilityRequest,
    ProspectContactVerificationRequest,
    ProspectCreateRequest,
    ProspectingAutopilotRequest,
    ProspectingSearchRequest,
    ResearchCreateRequest,
    SuppressionCreateRequest,
    SuppressionDeactivateRequest,
)
from app.services.auth_service import SessionPrincipal
from app.services.lead_scoring import update_lead_score
from app.services.opportunity_service import analyze_company_opportunities
from app.services.outreach_eligibility import evaluate_outreach_eligibility
from app.services.prospect_service import (
    create_company,
    create_prospect,
    get_company,
    get_company_prospects,
    list_companies,
    search_prospects,
    update_contact_verification,
)
from app.services.prospecting_service import (
    dismiss_discovery_candidate,
    import_discovery_candidate,
    list_discovery_candidates,
    list_discovery_searches,
    run_company_discovery,
)
from app.services.prospecting_autopilot_service import (
    configure_autopilot,
    get_autopilot_state,
    run_autopilot,
)
from app.services.research_service import (
    get_company_research,
    get_research_by_id,
    save_company_research,
)
from app.services.suppression_service import add_suppression, remove_suppression


router = APIRouter(prefix="/api", tags=["business workflows"])


def _raise_request_error(error: ValueError) -> None:
    """Convert service validation failures to a safe, useful API response."""

    message = str(error)
    if "does not exist" in message:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=message,
        ) from None

    if "already exists" in message:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=message,
        ) from None

    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=message,
    ) from None


@router.get("/companies")
def list_company_records(
    search_term: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=100),
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """List companies and prospect counts for the local operator dashboard."""

    return list_companies(search_term=search_term, limit=limit)


@router.get("/companies/{company_id}")
def get_company_record(
    company_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> dict:
    """Read one company and its current business-development state."""

    company = get_company(company_id)
    if not company:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company does not exist.",
        )
    return company


@router.post(
    "/companies",
    status_code=status.HTTP_201_CREATED,
)
def create_company_record(
    payload: CompanyCreateRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Create a company without silently overwriting a duplicate."""

    try:
        company_id = create_company(**payload.model_dump())
    except ValueError as error:
        _raise_request_error(error)

    company = get_company(company_id)
    if not company:
        raise RuntimeError("Created company could not be retrieved.")
    return company


@router.get("/companies/{company_id}/prospects")
def list_company_prospects(
    company_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """List prospects belonging to one company."""

    if not get_company(company_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company does not exist.",
        )
    return get_company_prospects(company_id)


@router.post(
    "/companies/{company_id}/prospects",
    status_code=status.HTTP_201_CREATED,
)
def create_company_prospect(
    company_id: int,
    payload: ProspectCreateRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Add a prospect to an existing company."""

    try:
        prospect_id = create_prospect(company_id=company_id, **payload.model_dump())
    except ValueError as error:
        _raise_request_error(error)

    for prospect in get_company_prospects(company_id):
        if prospect["id"] == prospect_id:
            return prospect
    raise RuntimeError("Created prospect could not be retrieved.")


@router.get("/prospects")
def find_prospects(
    search_term: str | None = Query(default=None, max_length=255),
    industry: str | None = Query(default=None, max_length=255),
    country: str | None = Query(default=None, max_length=255),
    min_score: int | None = Query(default=None, ge=0, le=100),
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """Search prospects by contact, company, location, or lead score."""

    return search_prospects(search_term, industry, country, min_score)


@router.get("/prospecting/searches")
def list_prospecting_searches(
    limit: int = Query(default=12, ge=1, le=50),
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """List recent public-web company discovery runs."""

    return list_discovery_searches(limit)


@router.post("/prospecting/searches", status_code=status.HTTP_201_CREATED)
def create_prospecting_search(
    payload: ProspectingSearchRequest,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Find company candidates through public web search for local review."""

    try:
        return run_company_discovery(
            **payload.model_dump(),
            created_by_user_id=principal.user.id,
        )
    except ValueError as error:
        _raise_request_error(error)


@router.get("/prospecting/searches/{search_id}/candidates")
def list_prospecting_candidates(
    search_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """Show the locally saved candidate queue for a discovery run."""

    try:
        return list_discovery_candidates(search_id)
    except ValueError as error:
        _raise_request_error(error)


@router.post("/prospecting/candidates/{candidate_id}/import")
def import_prospecting_candidate(
    candidate_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Add a user-reviewed company candidate to the pipeline."""

    try:
        return import_discovery_candidate(candidate_id)
    except ValueError as error:
        _raise_request_error(error)


@router.post("/prospecting/candidates/{candidate_id}/dismiss")
def dismiss_prospecting_candidate(
    candidate_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Hide an unsuitable company candidate while retaining its audit record."""

    try:
        return dismiss_discovery_candidate(candidate_id)
    except ValueError as error:
        _raise_request_error(error)


@router.get("/prospecting/autopilot")
def get_prospecting_autopilot(
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> dict:
    """Read Harvey's current local prospecting mission and run history."""

    return get_autopilot_state()


@router.put("/prospecting/autopilot")
def update_prospecting_autopilot(
    payload: ProspectingAutopilotRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.MANAGE_AUTOMATIONS)
    ),
) -> dict:
    """Configure the admin-controlled local prospecting mission."""

    try:
        return configure_autopilot(**payload.model_dump())
    except ValueError as error:
        _raise_request_error(error)


@router.post("/prospecting/autopilot/run")
def run_prospecting_autopilot(
    _: SessionPrincipal = Depends(
        require_permission(Permission.MANAGE_AUTOMATIONS)
    ),
) -> dict:
    """Run one deliberate prospecting cycle using the saved mission."""

    try:
        return run_autopilot(force=True)
    except ValueError as error:
        _raise_request_error(error)


@router.get("/companies/{company_id}/research")
def list_research(
    company_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """List research evidence associated with one company."""

    if not get_company(company_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company does not exist.",
        )
    return get_company_research(company_id)


@router.post(
    "/companies/{company_id}/research",
    status_code=status.HTTP_201_CREATED,
)
def create_research(
    company_id: int,
    payload: ResearchCreateRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Save a research finding and its supporting evidence."""

    try:
        research_id = save_company_research(
            company_id=company_id,
            **payload.model_dump(),
        )
    except ValueError as error:
        _raise_request_error(error)

    research = get_research_by_id(research_id)
    if not research:
        raise RuntimeError("Created research record could not be retrieved.")
    return research


@router.get("/companies/{company_id}/opportunities")
def list_opportunities(
    company_id: int,
    _: SessionPrincipal = Depends(
        require_permission(Permission.READ_BUSINESS_DATA)
    ),
) -> list[dict]:
    """Derive possible Nova Tek services from saved research evidence."""

    try:
        return analyze_company_opportunities(company_id)
    except ValueError as error:
        _raise_request_error(error)


@router.post("/prospects/{prospect_id}/score")
def score_prospect(
    prospect_id: int,
    payload: LeadScoreRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Calculate and persist an evidence-grounded lead score."""

    try:
        return update_lead_score(
            prospect_id=prospect_id,
            criteria=payload.criteria,
            evidence=payload.evidence,
        )
    except ValueError as error:
        _raise_request_error(error)


@router.post("/prospects/{prospect_id}/outreach-eligibility")
def check_outreach_eligibility(
    prospect_id: int,
    payload: OutreachEligibilityRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Determine whether a prospect may proceed toward outreach."""

    try:
        return evaluate_outreach_eligibility(
            prospect_id=prospect_id,
            **payload.model_dump(),
        )
    except ValueError as error:
        _raise_request_error(error)


@router.patch("/prospects/{prospect_id}/contact-verification")
def set_prospect_contact_verification(
    prospect_id: int,
    payload: ProspectContactVerificationRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.OPERATE_BUSINESS_DATA)
    ),
) -> dict:
    """Record the operator's current verification state for a contact."""

    try:
        return update_contact_verification(
            prospect_id, payload.contact_verification
        )
    except ValueError as error:
        _raise_request_error(error)


@router.post(
    "/suppressions",
    status_code=status.HTTP_201_CREATED,
)
def create_suppression(
    payload: SuppressionCreateRequest,
    _: SessionPrincipal = Depends(
        require_permission(Permission.MANAGE_SUPPRESSIONS)
    ),
) -> dict:
    """Create a permanent contact restriction; administrators only."""

    try:
        return add_suppression(**payload.model_dump())
    except ValueError as error:
        _raise_request_error(error)


@router.post("/suppressions/{suppression_id}/deactivate")
def deactivate_suppression(
    suppression_id: int,
    payload: SuppressionDeactivateRequest,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.MANAGE_SUPPRESSIONS)
    ),
) -> dict:
    """Deactivate a suppression with the authenticated admin as audit actor."""

    try:
        return remove_suppression(
            suppression_id=suppression_id,
            actor=principal.user.email,
            removal_reason=payload.removal_reason,
            authorization_reference=payload.authorization_reference,
        )
    except ValueError as error:
        _raise_request_error(error)
