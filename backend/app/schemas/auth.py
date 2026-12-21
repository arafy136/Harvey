"""Request and response models for the authentication API."""

from pydantic import BaseModel, Field

from app.core.access import Role


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    remember: bool = False


class CreateOperatorRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=1024)
    name: str = Field(default="", max_length=80)
    role: Role = Role.OPERATOR


class UpdateUserRequest(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    password: str | None = Field(default=None, min_length=12, max_length=1024)
    active: bool | None = None
    role: Role | None = None


class UserResponse(BaseModel):
    id: int
    email: str
    role: Role
    account_status: str
    created_at: str
    last_login_at: str | None
    name: str = ""


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: str
    user: UserResponse


class MessageResponse(BaseModel):
    message: str
