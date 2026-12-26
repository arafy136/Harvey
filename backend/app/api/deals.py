"""Meetings, price rules, proposals and won clients. Owner only."""

from fastapi import APIRouter
from pydantic import Field

from app.api.followups import OUTREACH, Strict
from app.api.lead_scoring import _try
from app.services import deal_service as deals, onboarding_service as onboarding
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/deals", tags=["deals"])


class RulesIn(Strict):
    business: str = Field(max_length=80)
    contact: str = Field(max_length=200)
    currency: str = Field(max_length=3)
    max_discount: float
    upfront: float
    valid_days: int
    terms: str = Field(max_length=4000)
    prices: list[dict] = Field(max_length=60)
    checklist: list[str] = Field(max_length=60)


class ProposalIn(Strict):
    lead_id: int | None = None
    company: str = Field(default="", max_length=160)
    person: str = Field(default="", max_length=120)
    title: str = Field(default="", max_length=160)
    intro: str = Field(default="", max_length=4000)
    items: list[dict] = Field(max_length=40)
    discount: float = 0
    upfront: float | None = None
    valid_until: str = Field(default="", max_length=10)


class StatusIn(Strict):
    status: str = Field(max_length=20)


class ClientIn(Strict):
    status: str | None = Field(default=None, max_length=30)
    due: str | None = Field(default=None, max_length=10)
    notes: str | None = Field(default=None, max_length=10000)
    project_name: str | None = Field(default=None, max_length=255)


class TaskIn(Strict):
    title: str = Field(min_length=1, max_length=200)


@router.get("/meetings")
def meetings(principal: SessionPrincipal = OUTREACH):
    return deals.meetings()


@router.post("/meetings/{lead_id}/calendar")
def calendar(lead_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: deals.open_calendar(lead_id))
    return {"ok": True}


@router.put("/rules")
def rules(payload: RulesIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: deals.save_rules(payload.model_dump()))


@router.get("/proposals")
def proposals(principal: SessionPrincipal = OUTREACH):
    return deals.proposals()


@router.post("/proposals")
def create(payload: ProposalIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: deals.save_proposal(payload.model_dump()))


@router.put("/proposals/{proposal_id}")
def change(proposal_id: int, payload: ProposalIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: deals.save_proposal(payload.model_dump(), proposal_id))


@router.delete("/proposals/{proposal_id}")
def delete(proposal_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: deals.delete_proposal(proposal_id))
    return {"ok": True}


@router.post("/proposals/{proposal_id}/status")
def status(proposal_id: int, payload: StatusIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: deals.set_status(proposal_id, payload.status, by=principal.user))


@router.get("/proposals/{proposal_id}/text")
def text(proposal_id: int, principal: SessionPrincipal = OUTREACH):
    return {"text": _try(lambda: deals.as_text(proposal_id))}


@router.post("/proposals/{proposal_id}/pdf")
def pdf(proposal_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: deals.save_pdf(proposal_id))


@router.get("/clients")
def clients(principal: SessionPrincipal = OUTREACH):
    return deals.clients()


@router.get("/clients/{project_id}")
def client(project_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: deals.client(project_id))


@router.patch("/clients/{project_id}")
def update_client(project_id: int, payload: ClientIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: deals.update_client(project_id, **payload.model_dump()))


@router.post("/clients/{project_id}/tasks")
def add_task(project_id: int, payload: TaskIn, principal: SessionPrincipal = OUTREACH):
    _try(lambda: onboarding.create_onboarding_task(project_id, payload.title))
    return _try(lambda: deals.client(project_id))


@router.post("/clients/{project_id}/tasks/{task_id}")
def set_task(project_id: int, task_id: int, payload: StatusIn, principal: SessionPrincipal = OUTREACH):
    _try(lambda: onboarding.update_task_status(task_id, payload.status))
    return _try(lambda: deals.client(project_id))
