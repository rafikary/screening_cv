import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PENDING_CANDIDATE_DISPLAY_NAME = "Kandidat sedang diproses"


class CandidateContactFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=40)
    location: str | None = Field(default=None, max_length=240)

    @field_validator("email", "phone", "location", mode="before")
    @classmethod
    def trim_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized):
            raise ValueError("A valid email address is required")
        return normalized

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not re.fullmatch(r"[+0-9() .-]{3,40}", value):
            raise ValueError("Phone contains unsupported characters")
        return value


class CandidateCreate(CandidateContactFields):
    display_name: str = Field(
        default=PENDING_CANDIDATE_DISPLAY_NAME,
        min_length=2,
        max_length=240,
    )

    @field_validator("display_name", mode="before")
    @classmethod
    def trim_display_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class CandidatePatch(CandidateContactFields):
    display_name: str | None = Field(default=None, min_length=2, max_length=240)

    @field_validator("display_name", mode="before")
    @classmethod
    def trim_display_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def require_change(self) -> "CandidatePatch":
        if not self.model_dump(exclude_unset=True):
            raise ValueError("At least one candidate field must be provided")
        return self


class CandidateDocumentSummary(BaseModel):
    id: int
    file_name: str
    mime_type: str
    file_size: int
    document_version: int
    processing_status: str
    created_at: datetime
    updated_at: datetime


class CandidateListItem(BaseModel):
    id: int
    display_name: str
    location: str | None
    status: str
    document_count: int
    latest_document_status: str | None
    created_at: datetime
    updated_at: datetime


class CandidateResponse(CandidateListItem):
    organization_id: int
    email: str | None
    phone: str | None
    created_by: int | None
    documents: list[CandidateDocumentSummary]


class CandidateIntakeResponse(BaseModel):
    candidate: CandidateResponse
    document: CandidateDocumentSummary


class CandidateListResponse(BaseModel):
    items: list[CandidateListItem]
    total: int
    limit: int
    offset: int
