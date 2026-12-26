"""Goals the owner gives in plain words. Owner only."""

from fastapi import APIRouter
from pydantic import Field

from app.api.followups import OUTREACH, Strict
from app.api.lead_scoring import _try
from app.services import goal_service as goals
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/goals", tags=["goals"])


class GoalIn(Strict):
    text: str = Field(max_length=2000)


@router.get("")
def overview(principal: SessionPrincipal = OUTREACH):
    return goals.overview()


@router.post("")
def add(payload: GoalIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: goals.add(payload.text))


@router.post("/{goal_id}/stop")
def stop(goal_id: int, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: goals.stop(goal_id))


@router.delete("/{goal_id}")
def remove(goal_id: int, principal: SessionPrincipal = OUTREACH):
    _try(lambda: goals.remove(goal_id))
    return {"ok": True}
