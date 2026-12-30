"""First emails API: researched drafts, the mailbox to send from, and the owner's click that sends."""

from fastapi import APIRouter, HTTPException, status
from pydantic import Field

from app.api.followups import OUTREACH, WORK, Strict, _fail, _who
from app.services import auto_send, first_email_service as first, loss_estimate
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/first-emails", tags=["first-emails"])


class DraftPatch(Strict):
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=8000)
    to_email: str | None = Field(default=None, max_length=254)
    mailbox_id: int | None = None
    hold: bool | None = None


class EstimateIn(Strict):
    enabled: bool | None = None
    numbers: dict[str, list[int]] | None = Field(default=None, max_length=40)


class AutoIn(Strict):
    enabled: bool | None = None
    mailboxes: list[int] | None = Field(default=None, max_length=30)
    low: int | None = None
    high: int | None = None
    from_hour: int | None = None
    to_hour: int | None = None


class SendIn(Strict):
    mailbox_id: int


def _own_draft(principal, draft_id):
    try:
        owner = first.draft_owner(draft_id)
    except ValueError as error:
        _fail(error)
    if owner != _who(principal):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This draft is not yours.")


@router.get("")
def overview(principal: SessionPrincipal = WORK):
    owner = _who(principal)
    return {"drafts": first.drafts(owner), "mailboxes": first.mailboxes(owner)}


@router.get("/estimate")
def estimate(principal: SessionPrincipal = OUTREACH):
    return loss_estimate.settings()


@router.put("/estimate")
def change_estimate(payload: EstimateIn, principal: SessionPrincipal = OUTREACH):
    try:
        return loss_estimate.update(payload.enabled, payload.numbers)
    except ValueError as error:
        _fail(error)


@router.get("/auto")
def automatic(principal: SessionPrincipal = OUTREACH):
    return auto_send.overview()


@router.put("/auto")
def change_automatic(payload: AutoIn, principal: SessionPrincipal = OUTREACH):
    try:
        auto_send.update(**payload.model_dump())
        return auto_send.overview()
    except ValueError as error:
        _fail(error)


@router.get("/missing")
def missing(principal: SessionPrincipal = WORK):
    try:
        return {"leads": first.without_draft(_who(principal))}
    except ValueError as error:
        _fail(error)


@router.post("/write/{lead_id}")
def write(lead_id: int, principal: SessionPrincipal = WORK):
    try:
        return {"id": first.write_for(lead_id, _who(principal))}
    except ValueError as error:
        _fail(error)


@router.patch("/{draft_id}")
def edit(draft_id: int, payload: DraftPatch, principal: SessionPrincipal = WORK):
    _own_draft(principal, draft_id)
    try:
        first.edit_draft(draft_id, **payload.model_dump())
        return {"ok": True}
    except ValueError as error:
        _fail(error)


@router.post("/{draft_id}/send")
def send(draft_id: int, payload: SendIn, principal: SessionPrincipal = WORK):
    _own_draft(principal, draft_id)
    try:
        return first.send(draft_id, payload.mailbox_id)
    except ValueError as error:
        _fail(error)
