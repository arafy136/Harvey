"""Computer page API: folders, files, apps. Administrators only."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.access import Permission
from app.core.permissions import require_permission
from app.services import desktop_service as desk
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/desktop", tags=["desktop"])
ADMIN = Depends(require_permission(Permission.APPROVE_SYSTEM_ACTIONS))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FolderAdd(Strict):
    path: str = Field(max_length=500)
    label: str = Field(default="", max_length=80)
    access: str = Field(default="read", pattern="^(read|read_write)$")


class FolderChange(Strict):
    access: str | None = Field(default=None, pattern="^(read|read_write)$")
    enabled: bool | None = None
    label: str | None = Field(default=None, max_length=80)


class FileWrite(Strict):
    path: str = Field(max_length=500)
    content: str = Field(max_length=500_000)
    mode: str = Field(default="create", pattern="^(create|overwrite|append)$")


class PathOnly(Strict):
    path: str = Field(default="", max_length=500)


class AppAdd(Strict):
    path: str = Field(max_length=500)
    label: str = Field(default="", max_length=60)


class AppChange(Strict):
    enabled: bool


class Website(Strict):
    url: str = Field(max_length=2048)


def _run(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except desk.DesktopError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from None


def _who(principal):
    return {"actor_type": "user", "actor_id": principal.user.id}


@router.get("")
def overview(_: SessionPrincipal = ADMIN) -> dict:
    return desk.computer_overview()


@router.post("/folders", status_code=status.HTTP_201_CREATED)
def add_folder(payload: FolderAdd, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.add_folder, payload.path, payload.label, payload.access, **_who(principal))


@router.patch("/folders/{folder_id}")
def change_folder(folder_id: int, payload: FolderChange, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.update_folder, folder_id, payload.access, payload.enabled, payload.label, **_who(principal))


@router.delete("/folders/{folder_id}")
def remove_folder(folder_id: int, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.remove_folder, folder_id, **_who(principal))


@router.get("/folders/{folder_id}/list")
def list_dir(folder_id: int, path: str = "", principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.list_dir, folder_id, path, **_who(principal))


@router.get("/folders/{folder_id}/file")
def read_file(folder_id: int, path: str, principal: SessionPrincipal = ADMIN) -> dict:
    result = _run(desk.read_file, folder_id, path, **_who(principal))
    result["versions"] = desk.list_versions(folder_id, result["path"])
    return result


@router.put("/folders/{folder_id}/file")
def write_file(folder_id: int, payload: FileWrite, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.write_file, folder_id, payload.path, payload.content, payload.mode, **_who(principal))


@router.post("/folders/{folder_id}/mkdir", status_code=status.HTTP_201_CREATED)
def make_folder(folder_id: int, payload: PathOnly, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.make_folder, folder_id, payload.path, **_who(principal))


@router.get("/folders/{folder_id}/find")
def find(folder_id: int, q: str, path: str = "", principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.find_files, folder_id, q, path, **_who(principal))


@router.post("/folders/{folder_id}/open")
def open_item(folder_id: int, payload: PathOnly, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.open_file, folder_id, payload.path, **_who(principal))


@router.post("/versions/{version_id}/restore")
def restore(version_id: int, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.restore_version, version_id, **_who(principal))


@router.post("/apps", status_code=status.HTTP_201_CREATED)
def add_app(payload: AppAdd, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.add_app, payload.path, payload.label, **_who(principal))


@router.patch("/apps/{app_id}")
def change_app(app_id: int, payload: AppChange, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.update_app, app_id, payload.enabled, **_who(principal))


@router.delete("/apps/{app_id}")
def remove_app(app_id: int, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.remove_app, app_id, **_who(principal))


@router.post("/apps/{app_id}/launch")
def launch(app_id: int, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.launch_app, app_id, **_who(principal))


@router.post("/website")
def website(payload: Website, principal: SessionPrincipal = ADMIN) -> dict:
    return _run(desk.open_website, payload.url, **_who(principal))
