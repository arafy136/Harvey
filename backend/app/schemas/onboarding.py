"""Request models for Harvey's internal client-onboarding workflow."""

from pydantic import BaseModel, Field


class OnboardingCreateRequest(BaseModel):
    company_id: int = Field(gt=0)
    project_name: str = Field(min_length=1, max_length=255)
    service_scope: str | None = Field(default=None, max_length=10000)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    target_start_date: str | None = Field(default=None, max_length=50)
    target_completion_date: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=10000)


class OnboardingTaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10000)
    due_date: str | None = Field(default=None, max_length=50)


class OnboardingTaskStatusRequest(BaseModel):
    status: str = Field(
        pattern="^(todo|in_progress|blocked|completed)$"
    )
