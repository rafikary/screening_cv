import re
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

VacancyStatus = Literal["draft", "published", "archived"]
RequirementVersionStatus = Literal["draft", "published", "archived"]
RequirementSourceType = Literal["extraction", "manual"]

ALLOWED_REQUIREMENT_TYPES = {
    "skill",
    "experience",
    "education",
    "achievement",
    "certification",
    "language",
    "location",
    "responsibility",
    "domain_knowledge",
    "availability",
    "custom",
}

_PROHIBITED_CULTURE_FIT_PATTERNS = (
    r"\bcultur(?:e|al)\s*(?:fit|match|alignment|add)\b",
    r"\bfit\s+(?:with|to)\s+(?:our|the|company)\s+culture\b",
    r"\b(?:cocok|kesesuaian|selaras)\s+(?:dengan\s+)?budaya\b",
    r"\bbudaya\s+(?:perusahaan|organisasi|kami)\b",
)


def contains_prohibited_culture_fit(*values: str | None) -> bool:
    text = " ".join(value for value in values if value)
    return any(
        re.search(pattern, text, flags=re.IGNORECASE)
        for pattern in _PROHIBITED_CULTURE_FIT_PATTERNS
    )


class RequirementInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    requirement_type: str = Field(alias="type", min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=240)
    canonical_name: str | None = Field(default=None, max_length=240)
    description: str | None = None
    required: bool = True
    weight: Decimal = Field(ge=0, le=100, max_digits=6, decimal_places=2)
    minimum_value: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    unit: str | None = Field(default=None, max_length=64)
    evidence: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("requirement_type")
    @classmethod
    def validate_type(cls, value: str) -> str:
        normalized = value.strip().lower().replace(" ", "_")
        if normalized not in ALLOWED_REQUIREMENT_TYPES:
            raise ValueError(f"Unsupported requirement type: {value}")
        return normalized

    @field_validator(
        "name", "canonical_name", "description", "unit", "evidence", mode="before"
    )
    @classmethod
    def trim_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def reject_culture_fit(self) -> "RequirementInput":
        if contains_prohibited_culture_fit(
            self.name,
            self.canonical_name,
            self.description,
            self.evidence,
        ):
            raise ValueError(
                "Culture fit cannot be used as a screening requirement; use an "
                "explicit observable behavior such as cross-functional work, "
                "delivery ownership, or stakeholder communication"
            )
        if self.requirement_type == "skill":
            self.required = False
        return self


class RequirementCollection(BaseModel):
    requirements: list[RequirementInput] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_total_weight(self) -> "RequirementCollection":
        total = sum((item.weight for item in self.requirements), Decimal(0))
        if total <= 0:
            raise ValueError("Requirement weights must have a total greater than zero")
        if total > 100:
            raise ValueError("Requirement weights must not exceed 100 in total")
        return self

    def validate_publish_weights(self) -> None:
        total = sum((item.weight for item in self.requirements), Decimal(0))
        if total != Decimal(100):
            raise ValueError("Published requirement weights must total exactly 100")


class VacancyCreate(BaseModel):
    title: str = Field(min_length=2, max_length=240)
    department: str | None = Field(default=None, max_length=160)
    description: str = Field(min_length=1)

    @field_validator("title", "department", "description", mode="before")
    @classmethod
    def trim_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class VacancyPatch(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=240)
    department: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def require_change(self) -> "VacancyPatch":
        if not self.model_dump(exclude_unset=True):
            raise ValueError("At least one vacancy field must be provided")
        return self

    @field_validator("title", "department", "description", mode="before")
    @classmethod
    def trim_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class VacancyDocumentResponse(BaseModel):
    id: int
    vacancy_id: int
    file_name: str
    mime_type: str
    file_size: int
    file_hash: str
    storage_bucket: str
    document_version: int
    created_at: str


class RequirementResponse(RequirementInput):
    id: int


class RequirementVersionResponse(BaseModel):
    id: int
    version_number: int
    status: RequirementVersionStatus
    source_type: RequirementSourceType
    source_document_id: int | None = None
    schema_version: str
    extraction_provider: str | None = None
    extraction_model: str | None = None
    extraction_prompt_version: str | None = None
    requirements: list[RequirementResponse]
    created_at: str
    approved_at: str | None = None


class VacancyResponse(BaseModel):
    id: int
    organization_id: int
    title: str
    department: str | None
    description: str
    status: VacancyStatus
    source_document_id: int | None
    requirement_schema_version: str
    active_requirement_version: int | None
    created_by: int | None
    created_at: str
    updated_at: str
    requirement_version: RequirementVersionResponse | None = None


class VacancyListResponse(BaseModel):
    items: list[VacancyResponse]
    limit: int
    offset: int


class ExtractionRequest(BaseModel):
    source_text: str | None = Field(default=None, min_length=1)
    source_document_id: int | None = Field(default=None, gt=0)


class RequirementUpdateRequest(RequirementCollection):
    source_document_id: int | None = Field(default=None, gt=0)


class PublishRequest(BaseModel):
    version_number: int | None = Field(default=None, gt=0)


class ExtractionResponse(BaseModel):
    vacancy_id: int
    version: RequirementVersionResponse
