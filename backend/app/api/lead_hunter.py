"""Lead Hunter API: job post in, researched decision maker and email draft out."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.access import Permission
from app.core.permissions import require_permission
from app.services import lead_hunter_service as hunter
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/lead-hunter", tags=["lead-hunter"])
OPERATE = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA))
OUTREACH = Depends(require_permission(Permission.APPROVE_OUTREACH))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HuntIn(Strict):
    job_url: str = Field(default="", max_length=2000)
    job_text: str = Field(default="", max_length=20000)
    company_hint: str = Field(default="", max_length=200)
    client_info: str = Field(default="", max_length=4000)


class HuntPatch(Strict):
    status: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=4000)
    to_email: str | None = Field(default=None, max_length=254)
    email_subject: str | None = Field(default=None, max_length=200)
    email_body: str | None = Field(default=None, max_length=8000)
    chosen_person: int | None = Field(default=None, ge=0, le=10)
    company_name: str | None = Field(default=None, max_length=200)
    website: str | None = Field(default=None, max_length=500)
    client_info: str | None = Field(default=None, max_length=4000)


class SettingsIn(Strict):
    model: str | None = Field(default=None, max_length=60)
    sender_name: str | None = Field(default=None, max_length=120)
    sender_email: str | None = Field(default=None, max_length=254)
    signature: str | None = Field(default=None, max_length=1000)
    portfolio: str | None = Field(default=None, max_length=1000)
    services: str | None = Field(default=None, max_length=1000)
    rates: str | None = Field(default=None, max_length=1000)
    style_sample: str | None = Field(default=None, max_length=6000)
    company_name: str | None = Field(default=None, max_length=120)
    company_url: str | None = Field(default=None, max_length=300)
    always_include: str | None = Field(default=None, max_length=1500)
    opt_out: bool | None = None


def _run(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except hunter.LeadHunterError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from None


@router.get("")
def overview(_: SessionPrincipal = OPERATE) -> dict:
    return {"settings": hunter.get_settings(), "models": hunter.model_choices(), "hunts": hunter.list_hunts(),
            "columns": list(hunter.COLUMNS), "revenue": hunter.revenue_summary()}


@router.put("/settings")
def settings(payload: SettingsIn, _: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.update_settings, **payload.model_dump())


@router.post("/hunts", status_code=status.HTTP_201_CREATED)
def create(payload: HuntIn, principal: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.create_hunt, payload.job_url, payload.job_text, payload.company_hint, principal.user.id,
                client_info=payload.client_info)


@router.get("/hunts/{hunt_id}")
def detail(hunt_id: int, _: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.get_hunt, hunt_id)


@router.patch("/hunts/{hunt_id}")
def change(hunt_id: int, payload: HuntPatch, _: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.update_hunt, hunt_id, **payload.model_dump())


@router.post("/hunts/{hunt_id}/research")
def research_again(hunt_id: int, _: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.rerun, hunt_id)


@router.post("/hunts/{hunt_id}/redraft")
def redraft(hunt_id: int, _: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.redraft, hunt_id)


@router.delete("/hunts/{hunt_id}")
def remove(hunt_id: int, _: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.delete_hunt, hunt_id)


@router.get("/hunts/{hunt_id}/mailto")
def mailto(hunt_id: int, _: SessionPrincipal = OUTREACH) -> dict:
    _hunt, address, link = _run(hunter.email_payload, hunt_id)
    return {"to": address, "mailto": link}


@router.post("/hunts/{hunt_id}/open-email")
def open_email(hunt_id: int, _: SessionPrincipal = OUTREACH) -> dict:
    try:
        return _run(hunter.open_in_mail_app, hunt_id)
    except OSError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail=f"Windows could not open the email ({error.strerror or error}). "
                                   "Make sure Outlook is your default mail app.") from None


@router.get("/export")
def export(fmt: str = Query(default="csv", pattern="^(csv|tsv)$"), ids: str = Query(default="", max_length=4000),
           _: SessionPrincipal = OPERATE) -> Response:
    wanted = {int(x) for x in ids.split(",") if x.strip().isdigit()} or None
    body = hunter.export(fmt, wanted)
    if fmt == "tsv":
        return Response(body, media_type="text/plain; charset=utf-8")
    return Response("﻿" + body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="harvey-leads.csv"'})


# ---------------------------------------------------------------- autopilot: agents find jobs on their own

class OutcomeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(max_length=20)
    deal_value: float | None = None
    deal_currency: str = Field(default="USD", max_length=3)


@router.post("/hunts/{hunt_id}/outcome")
def outcome(hunt_id: int, payload: OutcomeIn, _: SessionPrincipal = OPERATE) -> dict:
    return _run(hunter.set_outcome, hunt_id, payload.outcome, payload.deal_value, payload.deal_currency)


class AutopilotIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_countries: str | None = Field(default=None, max_length=400)
    max_bids: int | None = None
    min_score: int | None = None
    enabled: bool | None = None
    every_hours: int | None = None
    max_per_run: int | None = None
    min_budget_usd: int | None = None
    max_age_hours: int | None = None
    keywords: str | None = Field(default=None, max_length=600)


@router.get("/autopilot")
def autopilot(_: SessionPrincipal = OPERATE) -> dict:
    from app.services import lead_autopilot
    return lead_autopilot.overview()


@router.put("/autopilot")
def autopilot_settings(payload: AutopilotIn, _: SessionPrincipal = OPERATE) -> dict:
    from app.services import lead_autopilot
    try:
        lead_autopilot.update(payload.model_dump(exclude_none=True))
    except lead_autopilot.AutopilotError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    return lead_autopilot.overview()


@router.post("/autopilot/run")
def autopilot_run(principal: SessionPrincipal = OPERATE) -> dict:
    from app.services import lead_autopilot
    task_id = lead_autopilot.schedule(force=True, actor_id=principal.user.id)
    if not task_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No active Market Researcher agent (Scout) to do the search.")
    return {"task_id": task_id, **lead_autopilot.overview()}
