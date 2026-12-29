"""Lead finder API: what was found, where Harvey looks, and what goes on into scoring. Owner only."""

from fastapi import APIRouter, Query
from pydantic import Field

from app.api.followups import OUTREACH, Strict
from app.api.lead_scoring import _try
from app.services import lead_finder as finder
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/lead-finder", tags=["lead-finder"])


class SettingsIn(Strict):
    enabled: bool | None = None
    daily_goal: int | None = None
    places: list[str] | None = Field(default=None, max_length=300)
    trades: list[str] | None = Field(default=None, max_length=40)
    sources: list[str] | None = Field(default=None, max_length=20)


class SearchIn(Strict):
    place: str = Field(default="", max_length=80)
    trade: str = Field(default="", max_length=30)


@router.get("")
def overview(tab: str = Query(default="request", pattern="^(business|no_website|request|added|known)$"), q: str = Query(default="", max_length=100),
             principal: SessionPrincipal = OUTREACH):
    return finder.overview(tab, q)


@router.put("/settings")
def settings(payload: SettingsIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: finder.update(**payload.model_dump()))


@router.post("/search")
def search(payload: SearchIn, principal: SessionPrincipal = OUTREACH):
    _try(lambda: finder.start(payload.place, payload.trade))
    return {"ok": True}


@router.post("/stop")
def stop(principal: SessionPrincipal = OUTREACH):
    finder.stop()
    return {"ok": True}


@router.post("/{lead_id}/add")
def add(lead_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: finder.add(lead_id))
    return {"ok": True}


@router.post("/{lead_id}/verify")
def verify(lead_id: int, principal: SessionPrincipal = OUTREACH):
    return {"message": _try(lambda: finder.look_up(lead_id))}


@router.post("/{lead_id}/first-email")
def first_email(lead_id: int, principal: SessionPrincipal = OUTREACH):
    return {"message": _try(lambda: finder.write_first(lead_id))}


@router.post("/{lead_id}/hide")
def hide(lead_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: finder.hide(lead_id))
    return {"ok": True}
