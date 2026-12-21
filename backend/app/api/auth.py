"""Authentication and administrator account-management endpoints."""

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.access import Permission, Role
from app.core.authentication import get_current_principal
from app.core.permissions import require_permission
from app.schemas.auth import (
    CreateOperatorRequest,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    UpdateUserRequest,
    UserResponse,
)
from app.services.auth_service import (
    AuthenticationError,
    SessionPrincipal,
    authenticate_user,
    create_user,
    disable_user,
    list_users,
    revoke_session,
    update_user,
)


router = APIRouter(prefix="/auth", tags=["authentication"])


def _user_response(principal_user) -> UserResponse:
    return UserResponse(
        id=principal_user.id,
        email=principal_user.email,
        role=principal_user.role,
        account_status=principal_user.account_status,
        created_at=principal_user.created_at,
        last_login_at=principal_user.last_login_at,
        name=principal_user.name,
    )


# Failed sign-ins are throttled so Harvey can be reached remotely (Cloudflare Tunnel) without
# allowing password guessing: 5 failures per address, or 20 per account, lock for 15 minutes.
_FAILURES: dict[str, list[float]] = {}
_FAILURE_LOCK = threading.Lock()
_WINDOW, _PER_ADDRESS, _PER_ACCOUNT = 15 * 60, 5, 20


def _client(request: Request) -> str:
    # Harvey listens on 127.0.0.1 only, so this header can come only from cloudflared on this PC.
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "local")


def _recent(key: str, now: float) -> list[float]:
    times = [t for t in _FAILURES.get(key, []) if now - t < _WINDOW]
    _FAILURES[key] = times
    return times


def _check_throttle(address: str, email: str) -> None:
    now = time.monotonic()
    with _FAILURE_LOCK:
        if len(_recent(f"ip:{address}", now)) >= _PER_ADDRESS or len(_recent(f"user:{email}", now)) >= _PER_ACCOUNT:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail="Too many failed sign-ins. Wait 15 minutes and try again.")


def _record_failure(address: str, email: str) -> None:
    now = time.monotonic()
    with _FAILURE_LOCK:
        for key in (f"ip:{address}", f"user:{email}"):
            _recent(key, now).append(now)


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request) -> LoginResponse:
    """Issue a bearer session after verifying an active local account."""

    address, email = _client(request), str(payload.email).strip().lower()
    _check_throttle(address, email)
    try:
        session = authenticate_user(payload.email, payload.password, remember=payload.remember)
    except (AuthenticationError, ValueError):
        _record_failure(address, email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    return LoginResponse(
        access_token=session.token,
        expires_at=session.expires_at,
        user=_user_response(session.principal.user),
    )


@router.post("/logout", response_model=MessageResponse)
def logout(
    principal: SessionPrincipal = Depends(get_current_principal),
) -> MessageResponse:
    """Revoke only the bearer session used for this request."""

    revoke_session(principal.session_id)
    return MessageResponse(message="Session revoked.")


@router.get("/me", response_model=UserResponse)
def current_user(
    principal: SessionPrincipal = Depends(get_current_principal),
) -> UserResponse:
    """Return the active account without revealing its password hash."""

    return _user_response(principal.user)


@router.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_operator(
    payload: CreateOperatorRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_USERS)),
) -> UserResponse:
    """Allow an administrator to add an operator account."""

    try:
        if payload.role == Role.ADMIN:
            raise ValueError("Staff accounts can be operator or sales, not admin.")
        user = create_user(payload.email, payload.password, role=payload.role, name=payload.name)
    except ValueError as error:
        message = str(error)
        status_code = (
            status.HTTP_409_CONFLICT
            if "already exists" in message
            else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        raise HTTPException(status_code=status_code, detail=message) from None

    return _user_response(user)


@router.post("/users/{user_id}/disable", response_model=UserResponse)
def disable_account(
    user_id: int,
    principal: SessionPrincipal = Depends(
        require_permission(Permission.MANAGE_USERS)
    ),
) -> UserResponse:
    """Disable a user and invalidate all of that user's active sessions."""

    if user_id == principal.user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot disable their own account.",
        )

    try:
        user = disable_user(user_id)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from None

    return _user_response(user)


@router.get("/users", response_model=list[UserResponse])
def all_accounts(
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_USERS)),
) -> list[UserResponse]:
    """Every account in this Harvey workspace, for the Team page."""

    return [_user_response(user) for user in list_users()]


@router.patch("/users/{user_id}", response_model=UserResponse)
def change_account(
    user_id: int,
    payload: UpdateUserRequest,
    principal: SessionPrincipal = Depends(require_permission(Permission.MANAGE_USERS)),
) -> UserResponse:
    """Rename a staff account, set a new password, change its role or switch it on or off."""

    if user_id == principal.user.id and (payload.active is False or (payload.role and payload.role != Role.ADMIN)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="You cannot switch off or demote your own account.")
    if payload.role == Role.ADMIN and user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Staff accounts can be operator or sales, not admin.")
    try:
        user = update_user(user_id, name=payload.name, password=payload.password,
                           active=payload.active, role=payload.role)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from None
    return _user_response(user)
