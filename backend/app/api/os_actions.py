"""Authenticated system-action proposals and administrator decisions."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from app.core.access import Permission, role_has_permission
from app.core.permissions import require_permission
from app.services.auth_service import SessionPrincipal
from app.services.os_action_service import OSActionError, list_actions, request_folder_listing, request_open_website, request_open_app, resolve_action, get_grants, set_grant

router = APIRouter(prefix="/api/os-actions", tags=["system actions"])


class FolderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["list_folder", "open_website", "open_app"] = "list_folder"
    relative_path: str = Field(default="", max_length=500)
    url: str = Field(default="", max_length=2048)
    app_name: Literal["", "notepad", "calculator"] = ""


@router.get("")
def get_actions(_: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA))):
    return list_actions()


@router.post("", status_code=201)
def propose_action(payload: FolderRequest, principal: SessionPrincipal = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA))):
    try:
        if payload.kind == "open_website":
            action = request_open_website(payload.url, principal.user.id)
        elif payload.kind == "open_app":
            action = request_open_app(payload.app_name, principal.user.id)
        else:
            action = request_folder_listing(payload.relative_path, principal.user.id)
        if role_has_permission(principal.user.role, Permission.APPROVE_SYSTEM_ACTIONS):
            return resolve_action(action["id"], principal.user.id, True, require_grant=True)
        return action
    except OSActionError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


class GrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


@router.get("/permissions")
def system_permissions(principal: SessionPrincipal = Depends(require_permission(Permission.APPROVE_SYSTEM_ACTIONS))):
    return get_grants(principal.user.id)


@router.put("/permissions/{kind}")
def update_system_permission(kind: str, payload: GrantRequest, principal: SessionPrincipal = Depends(require_permission(Permission.APPROVE_SYSTEM_ACTIONS))):
    try:
        return set_grant(principal.user.id, kind, payload.enabled)
    except OSActionError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.post("/{action_id}/approve")
def approve_action(action_id: int, principal: SessionPrincipal = Depends(require_permission(Permission.APPROVE_SYSTEM_ACTIONS))):
    try:
        return resolve_action(action_id, principal.user.id, True)
    except OSActionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.post("/{action_id}/deny")
def deny_action(action_id: int, principal: SessionPrincipal = Depends(require_permission(Permission.APPROVE_SYSTEM_ACTIONS))):
    try:
        return resolve_action(action_id, principal.user.id, False)
    except OSActionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
