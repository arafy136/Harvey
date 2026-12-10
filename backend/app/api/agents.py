"""Authenticated API for the agent workforce. The dashboard is the only UI."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.access import Permission
from app.core.permissions import require_permission
from app.services import agent_service as svc
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/agents", tags=["agents"])

READ = Depends(require_permission(Permission.READ_BUSINESS_DATA))
OPERATE = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA))
MANAGE = Depends(require_permission(Permission.MANAGE_AUTOMATIONS))


class AgentPayload(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    title: str | None = Field(default=None, max_length=120)
    role_key: str | None = None
    reports_to_agent_id: int | None = None
    instructions: str | None = Field(default=None, max_length=6000)
    brain: str | None = None
    skills: list[str] | None = None
    approval_tools: list[str] | None = None
    heartbeat_enabled: bool | None = None
    heartbeat_minutes: int | None = None
    wake_on_assignment: bool | None = None
    monthly_run_limit: int | None = None
    max_steps_per_run: int | None = None

    def changes(self):
        data = self.model_dump(exclude_unset=True)
        # reports_to may be cleared explicitly with null; other nulls mean "not provided".
        return {k: v for k, v in data.items() if v is not None or k == "reports_to_agent_id"}


class GoalPayload(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    owner_agent_id: int | None = None
    status: str | None = None
    replan: bool = False


class TaskPayload(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    assignee_agent_id: int | None = None
    goal_id: int | None = None
    priority: str | None = None
    status: str | None = None


class CommentPayload(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class DecisionPayload(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    note: str = Field(default="", max_length=1000)


def _call(function, *args):
    try:
        return function(*args)
    except svc.AgentError as error:
        message = str(error)
        code = status.HTTP_404_NOT_FOUND if "does not exist" in message else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail=message) from None


@router.get("/overview")
def overview(_: SessionPrincipal = READ) -> dict:
    return svc.workforce_overview()


@router.post("", status_code=status.HTTP_201_CREATED)
def hire(payload: AgentPayload, principal: SessionPrincipal = MANAGE) -> dict:
    return _call(svc.create_agent, payload.changes(), principal.user.id)


@router.patch("/{agent_id}")
def edit(agent_id: int, payload: AgentPayload, principal: SessionPrincipal = MANAGE) -> dict:
    return _call(svc.update_agent, agent_id, payload.changes(), principal.user.id)


@router.post("/{agent_id}/pause")
def pause(agent_id: int, principal: SessionPrincipal = MANAGE) -> dict:
    return _call(svc.set_agent_paused, agent_id, True, principal.user.id)


@router.post("/{agent_id}/resume")
def resume(agent_id: int, principal: SessionPrincipal = MANAGE) -> dict:
    return _call(svc.set_agent_paused, agent_id, False, principal.user.id)


@router.post("/{agent_id}/wake")
def wake(agent_id: int, principal: SessionPrincipal = MANAGE) -> dict:
    return _call(svc.wake_agent, agent_id, principal.user.id)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive(agent_id: int, principal: SessionPrincipal = MANAGE) -> None:
    _call(svc.archive_agent, agent_id, principal.user.id)


@router.get("/{agent_id}/runs")
def agent_runs(agent_id: int, _: SessionPrincipal = READ) -> list[dict]:
    return svc.list_runs(agent_id=agent_id, limit=30)


@router.post("/goals", status_code=status.HTTP_201_CREATED)
def new_goal(payload: GoalPayload, principal: SessionPrincipal = MANAGE) -> dict:
    return _call(svc.create_goal, payload.model_dump(exclude_unset=True), principal.user.id)


@router.patch("/goals/{goal_id}")
def edit_goal(goal_id: int, payload: GoalPayload, principal: SessionPrincipal = MANAGE) -> dict:
    return _call(svc.update_goal, goal_id, payload.model_dump(exclude_unset=True), principal.user.id)


@router.get("/tasks/list")
def tasks(goal_id: int | None = None, agent_id: int | None = None, _: SessionPrincipal = READ) -> list[dict]:
    return svc.list_tasks(goal_id=goal_id, agent_id=agent_id)


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def new_task(payload: TaskPayload, principal: SessionPrincipal = OPERATE) -> dict:
    return _call(svc.create_task, payload.model_dump(exclude_unset=True), principal.user.id)


@router.get("/tasks/{task_id}")
def task(task_id: int, _: SessionPrincipal = READ) -> dict:
    return _call(svc.get_task, task_id)


@router.patch("/tasks/{task_id}")
def edit_task(task_id: int, payload: TaskPayload, principal: SessionPrincipal = OPERATE) -> dict:
    return _call(svc.update_task, task_id, payload.model_dump(exclude_unset=True), principal.user.id)


@router.post("/tasks/{task_id}/comments", status_code=status.HTTP_201_CREATED)
def comment(task_id: int, payload: CommentPayload, principal: SessionPrincipal = OPERATE) -> dict:
    return _call(svc.comment_on_task, task_id, payload.body, principal.user.id)


@router.post("/approvals/{approval_id}")
def decide(approval_id: int, payload: DecisionPayload, principal: SessionPrincipal = MANAGE) -> dict[str, Any]:
    _call(svc.decide_approval, approval_id, payload.decision, payload.note, principal.user.id)
    return {"ok": True}
