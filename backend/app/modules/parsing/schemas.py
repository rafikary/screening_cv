import re
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ParsedPage(StrictSchema):
    page_number: int = Field(ge=1)
    markdown: str = ""
    success: bool = True
    confidence: float | None = Field(default=None, ge=0, le=1)


class DetectedSection(StrictSchema):
    name: str = Field(min_length=1, max_length=120)
    heading: str | None = Field(default=None, max_length=200)
    start_page: int = Field(ge=1)
    end_page: int = Field(ge=1)
    content: str

    @model_validator(mode="after")
    def valid_page_range(self) -> "DetectedSection":
        if self.end_page < self.start_page:
            raise ValueError("Section end_page must not precede start_page")
        return self


class ProviderParseResult(StrictSchema):
    pages: list[ParsedPage]
    provider_job_id: str | None = Field(default=None, max_length=200)
    parser_provider: str = Field(min_length=1, max_length=120)
    parser_version: str = Field(min_length=1, max_length=160)
    ocr_used: bool | None = None
    metadata: dict[str, object] = Field(default_factory=dict)


class NormalizedParse(StrictSchema):
    normalized_text: str
    pages: list[ParsedPage]
    sections: list[DetectedSection]


class CandidateSkillExtraction(StrictSchema):
    name: str = Field(min_length=1, max_length=200)
    canonical_name: str = Field(min_length=1, max_length=200)
    evidence_level: int = Field(ge=1, le=4)
    experience_months: int | None = Field(default=None, ge=0, le=1200)
    source_section: str | None = Field(default=None, max_length=120)
    source_page: int = Field(ge=1)
    source_text: str = Field(min_length=1, max_length=2000)


class CandidateExperienceExtraction(StrictSchema):
    company: str | None = Field(default=None, max_length=300)
    position: str | None = Field(default=None, max_length=300)
    start_date: str | None = None
    end_date: str | None = None
    is_current: bool = False
    dates_ambiguous: bool = False
    description: str | None = Field(default=None, max_length=4000)
    source_page: int = Field(ge=1)
    source_text: str = Field(min_length=1, max_length=2000)

    @field_validator("start_date", "end_date")
    @classmethod
    def valid_month(cls, value: str | None) -> str | None:
        if value is not None and not MONTH_PATTERN.fullmatch(value):
            raise ValueError("Dates must use YYYY-MM or null")
        return value

    @model_validator(mode="after")
    def valid_experience(self) -> "CandidateExperienceExtraction":
        if self.company is None and self.position is None:
            raise ValueError("Experience requires a company or position")
        if self.is_current and self.end_date is not None:
            raise ValueError("Current experience must have a null end_date")
        return self


class CandidateProfileExtraction(StrictSchema):
    summary: str | None = Field(default=None, max_length=3000)
    education_level: str | None = Field(default=None, max_length=120)
    skills: list[CandidateSkillExtraction] = Field(default_factory=list, max_length=200)
    experiences: list[CandidateExperienceExtraction] = Field(default_factory=list, max_length=100)


class ExtractionMetadata(StrictSchema):
    provider: str
    model: str
    prompt_version: str


class ProfileExtractionResult(StrictSchema):
    profile: CandidateProfileExtraction
    metadata: ExtractionMetadata


class ParseQualityResult(StrictSchema):
    score: Decimal
    extraction_score: Decimal
    signals: dict[str, float | int]
    manual_review_reasons: list[str]


class ParsedPageResponse(BaseModel):
    page_number: int
    markdown: str
    success: bool
    confidence: float | None


class DetectedSectionResponse(BaseModel):
    name: str
    heading: str | None
    start_page: int
    end_page: int
    content: str


class ParsedDocumentResponse(BaseModel):
    id: int
    organization_id: int
    document_id: int
    generation: int
    normalized_text: str
    pages: list[ParsedPageResponse]
    sections: list[DetectedSectionResponse]
    parse_metadata: dict
    quality_signals: dict
    parse_quality_score: Decimal
    schema_version: str
    quality_version: str
    parser_provider: str
    parser_version: str
    ocr_used: bool | None
    created_at: datetime


class CandidateExperienceResponse(BaseModel):
    id: int
    company: str | None
    position: str | None
    start_date: str | None
    end_date: str | None
    is_current: bool
    dates_ambiguous: bool
    description: str | None
    source_page: int
    source_text: str


class CandidateSkillResponse(BaseModel):
    id: int
    name: str
    canonical_name: str
    evidence_level: int
    experience_months: int | None
    source_section: str | None
    source_page: int
    source_text: str


class CandidateProfileResponse(BaseModel):
    id: int
    organization_id: int
    candidate_id: int
    source_document_id: int
    generation: int
    status: Literal["ready", "manual_review"]
    summary: str | None
    total_experience_months: int | None
    education_level: str | None
    profile_schema_version: str
    extraction_provider: str
    extraction_model: str
    extraction_prompt_version: str
    extraction_quality_score: Decimal
    parse_quality_score: Decimal
    manual_review_reasons: list[str]
    experiences: list[CandidateExperienceResponse]
    skills: list[CandidateSkillResponse]
    created_at: datetime
    updated_at: datetime
