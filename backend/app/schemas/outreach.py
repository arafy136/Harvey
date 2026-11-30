"""Request models for Harvey's internal outreach approval workflow."""

from pydantic import BaseModel, Field


class OutreachDraftCreateRequest(BaseModel):
    prospect_id: int = Field(gt=0)
    subject: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1, max_length=20000)


class OutreachReviewRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    note: str | None = Field(default=None, max_length=5000)
