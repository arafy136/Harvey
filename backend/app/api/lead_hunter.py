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


def _run(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except hunter.LeadHunterError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from None


@router.get("")
def overview(_: SessionPrincipal = OPERATE) -> dict:
    return {"settings": hunter.get_settings(), "models": list(hunter.MODEL_CHOICES), "hunts": hunter.list_hunts(),
            "columns": list(hunter.COLUMNS)}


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


@router.post("/browser/open")
def open_browser(site: str = Query(default="upwork", pattern="^(upwork|freelancer)$"), _: SessionPrincipal = OPERATE) -> dict:
    """Open Harvey's Chrome on Upwork's or Freelancer's sign-in page, so job links can be read there."""
    return {"message": _run(hunter.open_browser_for_sign_in, site)}
