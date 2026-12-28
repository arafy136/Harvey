"""The command center page: approvals, the phone and prospect checks. The owner (administrator) only, except the Dashboard numbers."""

from fastapi import APIRouter, Depends, Response
from pydantic import Field

from app.api.followups import WORK, Strict, _who
from app.api.lead_scoring import _try
from app.core.access import Permission
from app.core.permissions import require_permission
from app.services import command_service as command, phone_service as phone, site_check as prospects
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/command", tags=["command"])
ADMIN = Depends(require_permission(Permission.APPROVE_SYSTEM_ACTIONS))


class Answer(Strict):
    yes: bool


class Link(Strict):
    sid: str = Field(max_length=60)
    token: str = Field(max_length=80)
    phone: str = Field(max_length=30)
    call_from: str = Field(default="", max_length=30)
    whatsapp_from: str = Field(default="", max_length=40)


class Change(Strict):
    daily_on: bool | None = None
    daily_at: str | None = Field(default=None, max_length=5)
    calls_on: bool | None = None
    call_from: int | None = Field(default=None, ge=0, le=23)
    call_to: int | None = Field(default=None, ge=1, le=24)
    wait_minutes: int | None = Field(default=None, ge=1, le=240)
    calls_a_day: int | None = Field(default=None, ge=1, le=20)


@router.get("")
def overview(_: SessionPrincipal = ADMIN) -> dict:
    return command.overview()


@router.get("/dashboard")
def dashboard(principal: SessionPrincipal = WORK) -> dict:
    return command.dashboard(_who(principal))


@router.post("/asks/{ask_id}")
def answer(ask_id: int, payload: Answer, _: SessionPrincipal = ADMIN) -> dict:
    return {"message": _try(lambda: phone.answer(ask_id, payload.yes))}


@router.put("/phone")
def connect(payload: Link, _: SessionPrincipal = ADMIN) -> dict:
    return _try(lambda: phone.connect(payload.sid, payload.token, payload.phone, payload.call_from, payload.whatsapp_from))


@router.delete("/phone")
def disconnect(_: SessionPrincipal = ADMIN) -> dict:
    return phone.disconnect()


@router.patch("/phone")
def change(payload: Change, _: SessionPrincipal = ADMIN) -> dict:
    return _try(lambda: phone.change(payload.model_dump(exclude_none=True)))


@router.post("/phone/call")
def call(test: bool = False, _: SessionPrincipal = ADMIN) -> dict:
    return _try(lambda: phone.call_now(test))


@router.get("/phone/test")
def test_result(_: SessionPrincipal = ADMIN) -> dict:
    return phone.test_result()


@router.get("/phone/update")
def preview(_: SessionPrincipal = ADMIN) -> dict:
    return {"text": _try(lambda: phone.daily_text())}


@router.post("/phone/update")
def send(_: SessionPrincipal = ADMIN) -> dict:
    _try(lambda: phone.send_daily())
    return phone.status()


@router.post("/phone/template")
def template(_: SessionPrincipal = ADMIN) -> dict:
    return _try(lambda: phone.make_template())


@router.post("/check/{lead_id}")
def check(lead_id: int, principal: SessionPrincipal = ADMIN) -> dict:
    return {"id": _try(lambda: prospects.start(lead_id, principal.user.id))["id"]}


@router.get("/check/{lead_id}/picture")
def picture(lead_id: int, _: SessionPrincipal = ADMIN) -> Response:
    return Response(_try(lambda: prospects.picture(lead_id)), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
