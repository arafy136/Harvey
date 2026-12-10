"""Authentication and administrator account-management endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.access import Permission, Role
from app.core.authentication import get_current_principal
from app.core.permissions import require_permission
from app.schemas.auth import (
    CreateOperatorRequest,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    UserResponse,
)
from app.services.auth_service import (
    AuthenticationError,
    SessionPrincipal,
    authenticate_user,
    create_user,
    disable_user,
    revoke_session,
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
    )


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest) -> LoginResponse:
    """Issue a bearer session after verifying an active local account."""

    try:
        session = authenticate_user(payload.email, payload.password, remember=payload.remember)
    except (AuthenticationError, ValueError):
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
        user = create_user(payload.email, payload.password, role=Role.OPERATOR)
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
