"""Request models for local Harvey integration configuration."""

from pydantic import BaseModel, Field, SecretStr


class CpanelMailConfigurationRequest(BaseModel):
    account_email: str = Field(min_length=3, max_length=254)
    imap_host: str = Field(min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    smtp_host: str = Field(min_length=1, max_length=255)
    smtp_port: int = Field(default=465, ge=1, le=65535)
    password: SecretStr


class AssistantCalendarLinkRequest(BaseModel):
    account_email: str = Field(min_length=3, max_length=254)
