"""Request models for Harvey's authenticated business-workflow API."""

from typing import Any

from pydantic import BaseModel, Field, SecretStr


class CompanyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    website: str | None = Field(default=None, max_length=2048)
    industry: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)
    company_size: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    source: str | None = Field(default=None, max_length=255)


class ProspectCreateRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    job_title: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=100)
    linkedin_url: str | None = Field(default=None, max_length=2048)
    is_decision_maker: bool = False
    contact_verification: str = Field(
        default="unverified",
        pattern="^(verified|estimated|unverified)$",
    )


class ProspectContactVerificationRequest(BaseModel):
    contact_verification: str = Field(
        pattern="^(verified|estimated|unverified)$"
    )


class ProspectingSearchRequest(BaseModel):
    """Company-level target criteria for a public web discovery run."""

    search_query: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)
    company_size: str | None = Field(default=None, max_length=100)
    service_focus: str | None = Field(default=None, max_length=255)
    max_results: int = Field(default=10, ge=1, le=20)


class ProspectingAutopilotRequest(BaseModel):
    """Configuration for Harvey's single, local company-discovery mission."""

    enabled: bool = False
    search_query: str = Field(default="", max_length=500)
    industry: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)
    company_size: str | None = Field(default=None, max_length=100)
    service_focus: str | None = Field(default=None, max_length=255)
    run_interval_hours: int = Field(default=24, ge=1, le=168)
    max_results: int = Field(default=10, ge=1, le=20)
    auto_import_enabled: bool = False
    auto_import_min_score: int = Field(default=80, ge=0, le=100)


class MissionCreateRequest(BaseModel):
    """An outcome Harvey should turn into an auditable operating mission."""

    outcome: str = Field(min_length=3, max_length=5000)
    success_definition: str | None = Field(default=None, max_length=5000)
    priority: str = Field(default="normal", pattern="^(normal|high)$")


class OperatingContextRequest(BaseModel):
    """The durable single-business context used to plan future missions."""

    business_name: str = Field(min_length=1, max_length=255)
    services: str = Field(default="", max_length=5000)
    ideal_customer_profile: str = Field(default="", max_length=5000)
    brand_voice: str = Field(default="", max_length=1000)
    operating_constraints: str = Field(default="", max_length=5000)


class LeadSignalCreateRequest(BaseModel):
    """A public warm-intent post or cold website opportunity for review."""

    lane: str = Field(pattern="^(warm|cold)$")
    source_key: str = Field(
        pattern="^(manual_intent|public_website|upwork|freelancer|reddit|linkedin|threads)$"
    )
    title: str = Field(min_length=2, max_length=500)
    brief: str = Field(default="", max_length=10000)
    source_url: str | None = Field(default=None, max_length=2048)
    business_name: str | None = Field(default=None, max_length=255)
    budget_text: str | None = Field(default=None, max_length=500)
    target_website: str | None = Field(default=None, max_length=2048)


class LeadContactCandidateRequest(BaseModel):
    """Only public, business-relevant contact details may enter this queue."""

    full_name: str | None = Field(default=None, max_length=255)
    job_title: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=100)
    linkedin_url: str | None = Field(default=None, max_length=2048)
    source_url: str | None = Field(default=None, max_length=2048)
    visibility: str = Field(default="public_business", pattern="^(public_business|unknown)$")


class FreelancerConnectRequest(BaseModel):
    access_token: SecretStr = Field(min_length=1, max_length=4000)


class FreelancerSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=200)


class LeadSourceSetupRequest(BaseModel):
    """Provider-issued application credentials; the secret never enters SQLite."""

    client_id: str = Field(min_length=1, max_length=1000)
    client_secret: SecretStr = Field(min_length=1, max_length=4000)
    redirect_uri: str | None = Field(default=None, max_length=2048)


class ResearchCreateRequest(BaseModel):
    research_type: str = Field(min_length=1, max_length=100)
    finding: str = Field(min_length=1, max_length=10000)
    evidence: str = Field(min_length=1, max_length=20000)
    source_url: str | None = Field(default=None, max_length=2048)
    related_service: str | None = Field(default=None, max_length=255)
    confidence_level: str = Field(default="medium", pattern="^(high|medium|low)$")
    verification_status: str = Field(
        default="unverified",
        pattern="^(verified|estimated|unverified)$",
    )
    estimated_impact: str | None = Field(default=None, max_length=5000)


class LeadScoreRequest(BaseModel):
    criteria: dict[str, dict[str, Any]]
    evidence: str = Field(min_length=1, max_length=20000)


class OutreachEligibilityRequest(BaseModel):
    service_relevance_score: int = Field(ge=0, le=25)
    actual_need_score: int = Field(ge=0, le=20)
    business_suitable: bool
    opt_out: bool = False
    do_not_contact: bool = False


class SuppressionCreateRequest(BaseModel):
    identifier_type: str = Field(pattern="^(email|phone|other)$")
    identifier_value: str = Field(min_length=1, max_length=1000)
    suppression_scope: str = Field(pattern="^(contact|prospect|company)$")
    reason: str = Field(
        pattern="^(opt_out|complaint|invalid_contact|manual_block)$"
    )
    company_id: int | None = Field(default=None, gt=0)
    prospect_id: int | None = Field(default=None, gt=0)
    source: str | None = Field(default=None, max_length=255)


class SuppressionDeactivateRequest(BaseModel):
    removal_reason: str = Field(min_length=1, max_length=5000)
    authorization_reference: str = Field(min_length=1, max_length=255)
