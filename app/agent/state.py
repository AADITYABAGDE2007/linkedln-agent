from typing import Any, TypedDict
from pydantic import BaseModel, Field

class CertificateDetails(BaseModel):
    recipient_name: str | None = Field(default=None, description="Name printed as the certificate recipient")
    course_or_credential: str | None = Field(default=None, description="Course, certification, or credential title")
    issuer: str | None = Field(default=None, description="Issuing organization")
    issue_date: str | None = Field(default=None, description="Issue date as shown; do not infer")
    credential_id: str | None = Field(default=None, description="Credential ID, if visible")
    skills: list[str] = Field(default_factory=list, description="Skills explicitly shown on the certificate")
    evidence: list[str] = Field(default_factory=list, description="Short exact facts visible in the supplied source")
    uncertainty: list[str] = Field(default_factory=list, description="Fields that are unreadable or ambiguous")


class Evaluation(BaseModel):
    passed: bool
    score: int = Field(ge=0, le=100)
    issues: list[str] = Field(default_factory=list)


class AgentState(TypedDict, total=False):
    certificate_text: str
    image_data_url: str
    research_enabled: bool
    certificate: dict[str, Any]
    missing_fields: list[str]
    validation_status: str
    research_context: str
    post_text: str
    hashtags: list[str]
    evaluation: dict[str, Any]
    revision_count: int
    status: str