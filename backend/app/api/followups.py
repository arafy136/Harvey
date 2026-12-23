"""Follow-ups API: mailboxes, the Google Sheet link, settings, and the approval queue."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.access import Permission
from app.core.permissions import require_permission
from app.services import first_email_service, followup_service as followups
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/followups", tags=["followups"])
OPERATE = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA))
OUTREACH = Depends(require_permission(Permission.APPROVE_OUTREACH))
WORK = Depends(require_permission(Permission.WORK_LEADS))


def _mine(principal, lead_id):
    """Sales staff may touch only the leads given to them; admins touch every lead."""
    if not followups.can_work(principal.user, lead_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This lead is not assigned to you.")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MailboxIn(Strict):
    address: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=500)
    sender_name: str = Field(default="", max_length=80)
    imap_host: str = Field(default="", max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    smtp_host: str = Field(default="", max_length=255)
    smtp_port: int = Field(default=465, ge=1, le=65535)
    signature_html: str | None = Field(default=None, max_length=20000)
    sender_title: str | None = Field(default=None, max_length=80)
    sender_phone: str | None = Field(default=None, max_length=40)


class MailboxPatch(Strict):
    enabled: bool | None = None
    sender_name: str | None = Field(default=None, max_length=80)
    sender_title: str | None = Field(default=None, max_length=80)
    sender_phone: str | None = Field(default=None, max_length=40)
    signature_html: str | None = Field(default=None, max_length=20000)


class SheetIn(Strict):
    url: str = Field(max_length=500)


class SettingsIn(Strict):
    enabled: bool | None = None
    mode: str | None = Field(default=None, max_length=10)
    waits: list[int] | None = Field(default=None, max_length=5)
    daily_cap: int | None = None
    send_start_hour: int | None = None
    send_end_hour: int | None = None
    every_minutes: int | None = None
    sheet_tab: str | None = Field(default=None, max_length=100)
    templates: list[str] | None = Field(default=None, max_length=5)
    daily_target: int | None = None
    monthly_target: int | None = None


class LeadIn(Strict):
    values: dict[str, str] = Field(max_length=40)


class LeadEdit(Strict):
    values: dict[str, str] = Field(max_length=40)
    expect: dict[str, str] = Field(default_factory=dict, max_length=40)


class ItemPatch(Strict):
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=8000)


def _item_mine(principal, item_id):
    if followups.is_admin(principal.user):
        return
    try:
        owner = followups.item_owner(item_id)
    except ValueError as error:
        _fail(error)
    if owner != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This follow-up is not yours.")


def _fail(error):
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from None


def _who(principal):
    return followups.mine(principal.user)


def _sees(principal):
    return followups.view_of(principal.user)


@router.get("")
def overview(principal: SessionPrincipal = WORK):
    current = followups.settings()
    if not followups.is_admin(principal.user):
        current = {k: current[k] for k in ("enabled", "mode", "waits", "send_start_hour", "send_end_hour",
                                           "daily_target", "monthly_target", "max_followups") if k in current}
    return {"settings": current, "mailboxes": followups.list_mailboxes(_sees(principal)),
            "queue": followups.queue(limit=100, owner=_sees(principal)), "leads": followups.leads(owner=_sees(principal)),
            "me": {"admin": followups.is_admin(principal.user)}}


@router.get("/daily")
def daily(refresh: bool = False, principal: SessionPrincipal = WORK):
    return followups.daily_brief(refresh=refresh, owner=_who(principal))


@router.get("/mailboxes")
def mailboxes(principal: SessionPrincipal = WORK):
    return {"mailboxes": first_email_service.mailbox_settings(_who(principal), _sees(principal))}


@router.post("/mailboxes/{mailbox_id}/check")
def check_mailbox(mailbox_id: int, principal: SessionPrincipal = WORK):
    try:
        if not followups.is_admin(principal.user) and followups.mailbox_owner(mailbox_id) != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="That mailbox is not yours.")
        followups.check_mailbox(mailbox_id)
        return {"ok": True}
    except ValueError as error:
        _fail(error)


@router.post("/mailboxes")
def add_mailbox(payload: MailboxIn, principal: SessionPrincipal = WORK):
    try:
        followups.add_mailbox(**payload.model_dump(), owner_id=_who(principal))
        return followups.list_mailboxes(_sees(principal))
    except ValueError as error:
        _fail(error)


@router.patch("/mailboxes/{mailbox_id}")
def patch_mailbox(mailbox_id: int, payload: MailboxPatch, principal: SessionPrincipal = WORK):
    try:
        if not followups.is_admin(principal.user) and followups.mailbox_owner(mailbox_id) != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="That mailbox is not yours.")
        followups.set_mailbox(mailbox_id, **payload.model_dump())
        return followups.list_mailboxes(_sees(principal))
    except ValueError as error:
        _fail(error)


@router.post("/sheet/script")
def sheet_script(principal: SessionPrincipal = OUTREACH):
    return {"script": followups.sheet_script()}


@router.post("/sheet")
def connect_sheet(payload: SheetIn, principal: SessionPrincipal = OUTREACH):
    try:
        result = followups.connect_sheet(payload.url)
    except ValueError as error:
        _fail(error)
    return {**{k: v for k, v in result.items() if k != "leads"}, "leads": len(result["leads"]),
            "sample": result["leads"][:5]}


@router.get("/sheet")
def read_sheet(principal: SessionPrincipal = OPERATE):
    try:
        result = followups.read_sheet()
    except ValueError as error:
        _fail(error)
    return {**{k: v for k, v in result.items() if k != "leads"}, "leads": len(result["leads"]),
            "sample": result["leads"][:5]}


@router.get("/target")
def target(refresh: bool = False, principal: SessionPrincipal = WORK):
    return followups.today_target(refresh=refresh, owner=_who(principal))


@router.get("/live")
def live(principal: SessionPrincipal = WORK):
    """What is new in the Sent folders since the last look (emails sent from Outlook show up here)."""
    result = followups.watch_sent()
    return {**result, "target": followups.today_target(owner=_who(principal)) if result.get("new_emails") else None}


@router.get("/all-leads")
def all_leads(refresh: bool = False, principal: SessionPrincipal = OPERATE):
    try:
        return {**followups.all_leads(refresh=refresh), "column_order": followups.board_columns(principal.user.id)}
    except ValueError as error:
        _fail(error)


@router.get("/goal")
def goal(refresh: bool = False, principal: SessionPrincipal = WORK):
    return followups.month_goal(refresh=refresh, owner=_who(principal))


@router.get("/my-form")
def my_form(principal: SessionPrincipal = WORK):
    """The new-lead form for leads kept in Harvey (staff have no Google Sheet)."""
    return followups.native_form()


@router.post("/my-leads")
def add_my_lead(payload: LeadIn, principal: SessionPrincipal = WORK):
    if followups.is_admin(principal.user):
        _fail("Your leads go in your Google Sheet. This form is for staff.")
    try:
        return followups.add_native_lead(principal.user.id, payload.values)
    except ValueError as error:
        _fail(error)


@router.patch("/my-leads/{lead_id}")
def edit_my_lead(lead_id: int, payload: LeadEdit, principal: SessionPrincipal = WORK):
    try:
        owner = followups.lead_owner(lead_id)
        if not followups.is_admin(principal.user) and owner["owner_id"] != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This lead is not yours.")
        return followups.edit_native_lead(lead_id, payload.values)
    except ValueError as error:
        _fail(error)


@router.get("/sheet/form")
def sheet_form(principal: SessionPrincipal = OPERATE):
    try:
        return followups.sheet_form()
    except ValueError as error:
        _fail(error)


@router.post("/sheet/leads")
def add_lead(payload: LeadIn, principal: SessionPrincipal = OUTREACH):
    try:
        return followups.add_lead(payload.values)
    except ValueError as error:
        _fail(error)


@router.patch("/sheet/leads/{row}")
def edit_lead(row: int, payload: LeadEdit, principal: SessionPrincipal = OUTREACH):
    try:
        return followups.edit_lead(row, payload.values, payload.expect)
    except ValueError as error:
        _fail(error)


@router.patch("/settings")
def patch_settings(payload: SettingsIn, principal: SessionPrincipal = OUTREACH):
    try:
        return followups.update(payload.model_dump(exclude_none=True))
    except ValueError as error:
        _fail(error)


@router.post("/run")
def run_now(principal: SessionPrincipal = OUTREACH):
    """Hand the follow-up round to Quill now."""
    task_id = followups.schedule(force=True, actor_id=principal.user.id)
    if not task_id:
        _fail("Quill (the outreach writer) is not available.")
    return {"task_id": task_id}


@router.post("/queue/{item_id}/approve")
def approve(item_id: int, now: bool = True, principal: SessionPrincipal = WORK):
    _item_mine(principal, item_id)
    try:
        return followups.approve(item_id, now=now)
    except ValueError as error:
        _fail(error)


@router.post("/queue/{item_id}/skip")
def skip(item_id: int, principal: SessionPrincipal = WORK):
    _item_mine(principal, item_id)
    try:
        return followups.skip_item(item_id)
    except ValueError as error:
        _fail(error)


@router.patch("/queue/{item_id}")
def edit(item_id: int, payload: ItemPatch, principal: SessionPrincipal = WORK):
    _item_mine(principal, item_id)
    try:
        return followups.edit_item(item_id, **payload.model_dump())
    except ValueError as error:
        _fail(error)


class StageIn(Strict):
    stage: str = Field(default="", max_length=20)
    note: str | None = Field(default=None, max_length=500)


@router.patch("/leads/{lead_id}/stage")
def move_stage(lead_id: int, payload: StageIn, principal: SessionPrincipal = WORK):
    _mine(principal, lead_id)
    try:
        return followups.set_stage(lead_id, payload.stage, payload.note, by=principal.user)
    except ValueError as error:
        _fail(error)


@router.get("/leads/{lead_id}/brief")
def lead_brief(lead_id: int, refresh: bool = False, principal: SessionPrincipal = WORK):
    _mine(principal, lead_id)
    try:
        return followups.lead_brief(lead_id, refresh)
    except ValueError as error:
        _fail(error)


@router.get("/board")
def board(refresh: bool = False, principal: SessionPrincipal = WORK):
    """The deal board: every lead for an admin, only their own leads for sales staff."""
    try:
        if refresh:
            followups.LEADS_CACHE.clear()
        return {**followups.board_for(principal.user), "column_order": followups.board_columns(principal.user.id)}
    except ValueError as error:
        _fail(error)


class ColumnsIn(Strict):
    columns: list[str] = Field(max_length=20)


@router.put("/board/columns")
def save_columns(payload: ColumnsIn, principal: SessionPrincipal = WORK):
    return {"column_order": followups.set_board_columns(principal.user.id, payload.columns)}


class OrderIn(Strict):
    lead_ids: list[int] = Field(max_length=500)


@router.put("/board/order")
def save_order(payload: OrderIn, principal: SessionPrincipal = WORK):
    for lead_id in payload.lead_ids:
        _mine(principal, lead_id)
    followups.set_card_order(payload.lead_ids)
    return {"ok": True}


@router.get("/team/stats")
def stats(principal: SessionPrincipal = OUTREACH):
    return followups.team_stats()


class AssignIn(Strict):
    user_id: int | None = None


@router.patch("/leads/{lead_id}/assign")
def assign(lead_id: int, payload: AssignIn, principal: SessionPrincipal = OUTREACH):
    try:
        return followups.assign_lead(lead_id, payload.user_id, by=principal.user)
    except ValueError as error:
        _fail(error)


class ActivityIn(Strict):
    kind: str = Field(default="comment", pattern="^(comment|plan)$")
    text: str = Field(min_length=1, max_length=2000)


@router.post("/leads/{lead_id}/activity")
def add_activity(lead_id: int, payload: ActivityIn, principal: SessionPrincipal = WORK):
    _mine(principal, lead_id)
    try:
        followups.log_activity(lead_id, principal.user, payload.kind, payload.text)
        return {"activity": followups.activity(lead_id)}
    except ValueError as error:
        _fail(error)


@router.delete("/activity/{activity_id}")
def remove_activity(activity_id: int, principal: SessionPrincipal = WORK):
    try:
        followups.delete_activity(activity_id, principal.user)
        return {"ok": True}
    except ValueError as error:
        _fail(error)


class MeetingIn(Strict):
    at: str = Field(default="", max_length=19)          # UTC "YYYY-MM-DD HH:MM:SS"; empty clears it
    note: str = Field(default="", max_length=300)


@router.put("/leads/{lead_id}/meeting")
def meeting(lead_id: int, payload: MeetingIn, principal: SessionPrincipal = WORK):
    _mine(principal, lead_id)
    try:
        return followups.set_meeting(lead_id, payload.at, payload.note, by=principal.user)
    except ValueError as error:
        _fail(error)


@router.post("/leads/{lead_id}/stop")
def stop(lead_id: int, principal: SessionPrincipal = WORK):
    _mine(principal, lead_id)
    followups.stop_lead(lead_id)
    return {"ok": True}
