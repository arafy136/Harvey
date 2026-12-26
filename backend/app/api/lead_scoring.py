"""Lead scoring API: upload the day's companies, follow the research, see every score and its reasons. Owner only."""

import base64
import binascii

from fastapi import APIRouter, Query
from pydantic import Field

from app.api.followups import OUTREACH, Strict, _fail
from app.services import lead_scoring_line as line, score_check
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/lead-scoring", tags=["lead-scoring"])


class FileIn(Strict):
    name: str = Field(max_length=200)
    data: str = Field(min_length=1, max_length=14_000_000)  # base64


def _try(work):
    try:
        return work()
    except ValueError as error:
        _fail(error)


@router.get("")
def overview(tab: str = Query(default="passed", pattern="^(passed|low|working|problem|skipped)$"), q: str = Query(default="", max_length=100),
             principal: SessionPrincipal = OUTREACH):
    return line.overview(tab, q)


@router.get("/check")
def check(principal: SessionPrincipal = OUTREACH):
    return score_check.check()


@router.post("/upload")
def upload(payload: FileIn, principal: SessionPrincipal = OUTREACH):
    try:
        data = base64.b64decode(payload.data, validate=True)
    except binascii.Error:
        _fail(ValueError("The file did not arrive whole. Try again."))
    return _try(lambda: line.upload(payload.name, data))


@router.post("/stop")
def stop(principal: SessionPrincipal = OUTREACH):
    line.stop()
    return {"ok": True}


@router.post("/continue")
def go_on(principal: SessionPrincipal = OUTREACH):
    line.go_on()
    return {"ok": True}


@router.post("/retry")
def retry(principal: SessionPrincipal = OUTREACH):
    return _try(line.retry)


@router.post("/{row_id}/retry")
def retry_one(row_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: line.retry([row_id]))


@router.post("/{row_id}/write")
def write(row_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: line.write_missing(row_id))


@router.get("/{row_id}")
def details(row_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: line.details(row_id))
