"""Meetings, price rules, proposals and won clients. Owner only."""

from datetime import date

from fastapi import APIRouter
from pydantic import Field

from app.api.followups import OUTREACH, Strict
from app.api.lead_scoring import _try
from app.services import calendar_service as calendar_, card_service as cards, deal_service as deals, invoice_service as invoices, onboarding_service as onboarding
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
    pay_to: str = Field(default="", max_length=2000)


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


# ---------------------------------------------------------------- Google Calendar

class LinkIn(Strict):
    url: str = Field(max_length=500)


class HoursIn(Strict):
    from_hour: int
    to_hour: int
    days: list[int] = Field(max_length=7)


class BookIn(Strict):
    lead_id: int
    at: str = Field(max_length=40)
    minutes: int = 30
    invite: bool = False
    note: str = Field(default="", max_length=300)


@router.post("/calendar/script")
def calendar_script(principal: SessionPrincipal = OUTREACH):
    return {"script": calendar_.script()}


@router.put("/calendar")
def calendar_connect(payload: LinkIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: calendar_.connect(payload.url))


@router.delete("/calendar")
def calendar_disconnect(principal: SessionPrincipal = OUTREACH):
    return calendar_.disconnect()


@router.put("/calendar/hours")
def calendar_hours(payload: HoursIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: calendar_.set_hours(payload.from_hour, payload.to_hour, payload.days))


@router.get("/calendar/free")
def calendar_free(day: date, minutes: int = 30, lead_id: int | None = None, principal: SessionPrincipal = OUTREACH):
    return {"times": _try(lambda: calendar_.free(day, 1, minutes, lead_id))}


@router.post("/calendar/book")
def calendar_book(payload: BookIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: calendar_.book(payload.lead_id, payload.at, payload.minutes, payload.invite, payload.note, by=principal.user))


@router.delete("/calendar/book/{lead_id}")
def calendar_cancel(lead_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: calendar_.cancel(lead_id))
    return {"ok": True}


# ---------------------------------------------------------------- invoices

class InvoiceIn(Strict):
    proposal_id: int | None = None
    part: str = Field(default="", max_length=20)
    lead_id: int | None = None
    company: str = Field(default="", max_length=160)
    person: str = Field(default="", max_length=120)
    title: str = Field(default="", max_length=160)
    items: list[dict] = Field(default=[], max_length=40)
    days: int = 7


class PaymentIn(Strict):
    amount: float
    at: str = Field(max_length=10)
    how: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=300)


@router.get("/invoices")
def invoice_list(principal: SessionPrincipal = OUTREACH):
    return invoices.overview()


@router.post("/invoices")
def invoice_create(payload: InvoiceIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: invoices.from_proposal(payload.proposal_id, payload.part, payload.days) if payload.proposal_id else invoices.create(payload.model_dump()))


@router.delete("/invoices/{invoice_id}")
def invoice_delete(invoice_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: invoices.delete(invoice_id))
    return {"ok": True}


@router.post("/invoices/{invoice_id}/status")
def invoice_status(invoice_id: int, payload: StatusIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: invoices.set_status(invoice_id, payload.status))


@router.post("/invoices/{invoice_id}/payments")
def invoice_pay(invoice_id: int, payload: PaymentIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: invoices.pay(invoice_id, **payload.model_dump()))


@router.delete("/payments/{payment_id}")
def invoice_unpay(payment_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: invoices.unpay(payment_id))


@router.get("/invoices/{invoice_id}/text")
def invoice_text(invoice_id: int, principal: SessionPrincipal = OUTREACH):
    return {"text": _try(lambda: invoices.as_text(invoice_id))}


@router.post("/invoices/{invoice_id}/pdf")
def invoice_pdf(invoice_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: invoices.save_pdf(invoice_id))


# ---------------------------------------------------------------- card links from Payment Studio

class StudioIn(Strict):
    code: str = Field(max_length=600)
    notify: str = Field(max_length=200)


class CardIn(Strict):
    email: str = Field(default="", max_length=200)


@router.put("/card")
def card_connect(payload: StudioIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: cards.connect(payload.code, payload.notify))


@router.delete("/card")
def card_disconnect(principal: SessionPrincipal = OUTREACH):
    return cards.disconnect()


@router.post("/card/check")
def card_check(principal: SessionPrincipal = OUTREACH):
    return {"changed": _try(cards.check)}


@router.post("/invoices/{invoice_id}/card")
def card_make(invoice_id: int, payload: CardIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: cards.make(invoice_id, payload.email))


@router.delete("/invoices/{invoice_id}/card")
def card_cancel(invoice_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: cards.close(invoice_id))
    return _try(lambda: invoices.invoice(invoice_id))
