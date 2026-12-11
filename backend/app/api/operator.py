"""Operator API: whole-computer tasks, live screen, remote control and tunnel. Administrators only."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.access import Permission
from app.core.permissions import require_permission
from app.services import operator_agent as op
from app.services import operator_pc as pc
from app.services import tunnel_service as tunnel
from app.services.auth_service import SessionPrincipal
from app.core import focus

router = APIRouter(prefix="/api/operator", tags=["operator"])
ADMIN = Depends(require_permission(Permission.APPROVE_SYSTEM_ACTIONS))
NO_STORE = {"Cache-Control": "no-store"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Settings(Strict):
    enabled: bool | None = None
    approval_mode: str | None = Field(default=None, pattern="^(risky|everything|never)$")
    max_steps: int | None = Field(default=None, ge=5, le=200)


class TaskIn(Strict):
    prompt: str = Field(min_length=1, max_length=4000)


class ReplyIn(Strict):
    text: str = Field(min_length=1, max_length=2000)


class DecisionIn(Strict):
    approve: bool


class InputIn(Strict):
    kind: str = Field(pattern="^(click|scroll|type|key)$")
    data: dict
    image_width: int = Field(ge=100, le=10000)


class RemoteStart(Strict):
    mode: str = Field(pattern="^(quick|named)$")


class NamedTunnel(Strict):
    token: str = Field(default="", max_length=4000)
    hostname: str = Field(default="", max_length=253)


def _run(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except (op.OperatorError, pc.PCError, tunnel.TunnelError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from None


def _gemini_ready():
    import keyring
    from app.services import gemini_service
    try:
        return bool(focus.secret(gemini_service.SERVICE, gemini_service.ACCOUNT))
    except Exception:
        return False


@router.get("")
def overview(_: SessionPrincipal = ADMIN) -> dict:
    tasks = op.list_tasks()
    return {"settings": op.get_settings(), "tasks": tasks, "current": op.WORKER.current,
            "gemini_ready": _gemini_ready(), "remote": tunnel.status()}


@router.patch("/settings")
def change_settings(payload: Settings, _: SessionPrincipal = ADMIN) -> dict:
    return _run(op.update_settings, payload.enabled, payload.approval_mode, payload.max_steps)


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def create(payload: TaskIn, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(op.create_task, payload.prompt, principal.user.id)


@router.get("/tasks/{task_id}")
def task(task_id: int, _: SessionPrincipal = ADMIN) -> dict:
    return _run(op.get_task, task_id)


@router.post("/tasks/{task_id}/stop")
def stop(task_id: int, _: SessionPrincipal = ADMIN) -> dict:
    return _run(op.stop_task, task_id)


@router.post("/tasks/{task_id}/resume")
def resume(task_id: int, _: SessionPrincipal = ADMIN) -> dict:
    return _run(op.resume_task, task_id)


@router.post("/browser/open")
def open_browser(_: SessionPrincipal = ADMIN) -> dict:
    if not op.get_settings()["enabled"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Turn the Operator on first.")
    try:
        return {"message": op.open_harvey_browser()}
    except Exception as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from None


@router.post("/tasks/{task_id}/reply")
def reply(task_id: int, payload: ReplyIn, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(op.reply, task_id, payload.text, principal.user.id)


@router.post("/steps/{step_id}/decision")
def decision(step_id: int, payload: DecisionIn, _: SessionPrincipal = ADMIN) -> dict:
    return _run(op.decide, step_id, payload.approve)


@router.get("/steps/{step_id}/image")
def step_image(step_id: int, _: SessionPrincipal = ADMIN) -> Response:
    return Response(_run(op.step_image, step_id), media_type="image/jpeg", headers=NO_STORE)


@router.get("/screen")
def screen(width: int = 1280, _: SessionPrincipal = ADMIN) -> Response:
    if not op.get_settings()["enabled"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The Operator is switched off.")
    jpeg, _scale, _geometry = _run(pc.screenshot, max(480, min(1920, width)), 62)
    return Response(jpeg, media_type="image/jpeg", headers=NO_STORE)


@router.post("/input")
def owner_input(payload: InputIn, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(op.owner_input, payload.kind, payload.data, payload.image_width, principal.user.id)


@router.get("/remote")
def remote(_: SessionPrincipal = ADMIN) -> dict:
    return tunnel.status()


@router.post("/remote/install")
def remote_install(_: SessionPrincipal = ADMIN) -> dict:
    return _run(tunnel.install)


@router.post("/remote/start")
def remote_start(payload: RemoteStart, request: Request, _: SessionPrincipal = ADMIN) -> dict:
    server = request.scope.get("server") or ("127.0.0.1", 8000)
    return _run(tunnel.start, payload.mode, server[1])


@router.post("/remote/stop")
def remote_stop(_: SessionPrincipal = ADMIN) -> dict:
    return tunnel.stop(remember=True)


@router.put("/remote/named")
def remote_named(payload: NamedTunnel, _: SessionPrincipal = ADMIN) -> dict:
    return _run(tunnel.save_named, payload.token, payload.hostname)


@router.delete("/remote/named")
def remote_forget(_: SessionPrincipal = ADMIN) -> dict:
    return tunnel.forget_named()
