"""Inbox API: conversations sorted by status, and replies the owner writes."""

from fastapi import APIRouter
from pydantic import Field

from app.api.followups import OUTREACH, WORK, Strict, _fail, _who
from app.services import inbox_service as inbox, reply_writer
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


class KeyIn(Strict):
    key: str = Field(max_length=300)


class UpdateIn(KeyIn):
    status: str | None = Field(default=None, max_length=20)
    archived: bool | None = None
    read: bool | None = None


class ReplyIn(KeyIn):
    text: str = Field(max_length=8000)
    answers: str = Field(max_length=1000)


class DraftIn(KeyIn):
    wish: str = Field(default="", max_length=600)


class AutoIn(Strict):
    on: bool


@router.get("")
def overview(q: str = "", principal: SessionPrincipal = WORK):
    return inbox.overview(_who(principal), q[:100])


@router.get("/unread")
def unread(principal: SessionPrincipal = WORK):
    return {"unread": inbox.unread(_who(principal))}


@router.post("/sync")
def sync(principal: SessionPrincipal = WORK):
    return {"new": inbox.sync()["new"]}


@router.post("/open")
def open_conversation(payload: KeyIn, principal: SessionPrincipal = WORK):
    try:
        return inbox.open_conversation(_who(principal), payload.key)
    except ValueError as error:
        _fail(error)


@router.patch("")
def update(payload: UpdateIn, principal: SessionPrincipal = WORK):
    try:
        return inbox.update(_who(principal), payload.key, by=principal.user, status=payload.status,
                            archived=payload.archived, read=payload.read)
    except ValueError as error:
        _fail(error)


@router.post("/reply")
def reply(payload: ReplyIn, principal: SessionPrincipal = WORK):
    try:
        return inbox.reply(_who(principal), payload.key, payload.text, payload.answers)
    except ValueError as error:
        _fail(error)


@router.post("/draft")
def draft(payload: DraftIn, principal: SessionPrincipal = WORK):
    """Write an answer for the owner to read. It is never sent from here."""
    try:
        return reply_writer.write(_who(principal), payload.key, payload.wish)
    except ValueError as error:
        _fail(error)


@router.put("/auto-drafts")
def auto_drafts(payload: AutoIn, principal: SessionPrincipal = OUTREACH):
    return {"on": reply_writer.automatic(payload.on)}
