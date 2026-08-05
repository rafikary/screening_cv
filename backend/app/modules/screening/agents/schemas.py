from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.modules.screening.providers import (
    EvidenceGroundedOutput,
    RubricRating,
    ScoredEvaluationOutput,
)


class SkillSpecialistOutput(ScoredEvaluationOutput):
    skill: str = Field(min_length=1, max_length=200)
    evidence_level: int = Field(ge=0, le=5)
    professional_usage_months: int | None = Field(default=None, ge=0)
    recency_months: int | None = Field(default=None, ge=0)
    contexts: list[str] = Field(default_factory=list, max_length=10)
    impact_evidence: list[str] = Field(default_factory=list, max_length=10)


class ExperienceDimensions(BaseModel):
    relevant_duration: RubricRating
    role_similarity: RubricRating
    responsibility_similarity: RubricRating
    project_complexity: RubricRating
    ownership: RubricRating
    impact: RubricRating
    recency: RubricRating
    domain_similarity: RubricRating


class ExperienceRequirementAnalysis(BaseModel):
    job_requirement: str = Field(min_length=1, max_length=300)
    match_level: Literal["strong", "moderate", "weak", "unclear", "not_found"]
    evidence_chunk_ids: list[int] = Field(default_factory=list, max_length=10)
    missing_information: str | None = Field(default=None, max_length=600)


class ExperienceSpecialistOutput(ScoredEvaluationOutput):
    relevant_experience_months: int | None = Field(default=None, ge=0)
    contribution_level: Literal[
        "not_found",
        "exposed",
        "assisted",
        "primary_contributor",
        "owner",
        "led_implementation",
        "unclear",
    ]
    dimensions: ExperienceDimensions
    analysis: list[ExperienceRequirementAnalysis] = Field(max_length=20)

    @model_validator(mode="after")
    def preserve_uncertainty(self) -> "ExperienceSpecialistOutput":
        if (
            any(item.match_level == "unclear" for item in self.analysis)
            and self.match_status == "not_found"
            and self.evidence
        ):
            self.match_status = "manual_review"
        return self


class EducationSpecialistOutput(ScoredEvaluationOutput):
    formal_education_rating: RubricRating
    major_relevance_rating: RubricRating
    coursework_project_rating: RubricRating
    certification_rating: RubricRating
    alternative_qualification_rating: RubricRating
    experience_equivalence_rating: RubricRating
    qualification_path: Literal[
        "formal",
        "alternative",
        "combined",
        "unclear",
        "not_found",
    ]


class AchievementEvidence(BaseModel):
    description: str = Field(min_length=1, max_length=800)
    impact_category: Literal[
        "revenue",
        "latency",
        "quality",
        "process_speed",
        "conversion",
        "user_scale",
        "team_leadership",
        "delivery",
        "other",
    ]
    evidence_level: int = Field(ge=0, le=5)
    quantified_metric: str | None = Field(default=None, max_length=300)
    relevance_rating: RubricRating
    evidence_chunk_ids: list[int] = Field(default_factory=list, max_length=10)


class AchievementSpecialistOutput(ScoredEvaluationOutput):
    achievements: list[AchievementEvidence] = Field(default_factory=list, max_length=20)
    highest_evidence_level: int = Field(ge=0, le=5)

    @model_validator(mode="after")
    def validate_highest_evidence_level(self) -> "AchievementSpecialistOutput":
        if self.achievements:
            self.highest_evidence_level = max(
                item.evidence_level for item in self.achievements
            )
        else:
            self.highest_evidence_level = 0
        return self


class DomainConceptEvidence(BaseModel):
    concept: Literal[
        "accounting",
        "inventory",
        "procurement",
        "manufacturing",
        "payroll",
        "hris",
        "crm",
        "supply_chain",
        "finance",
        "multi_tenant_saas",
        "business_workflow",
        "other",
    ]
    evidence_summary: str = Field(min_length=1, max_length=800)
    match_basis: Literal["direct", "conceptual_equivalent"]
    relevance_rating: RubricRating
    evidence_chunk_ids: list[int] = Field(min_length=1, max_length=10)


class DomainSpecialistOutput(ScoredEvaluationOutput):
    target_domain: str = Field(min_length=1, max_length=300)
    concepts: list[DomainConceptEvidence] = Field(default_factory=list, max_length=20)
    direct_domain_rating: RubricRating
    conceptual_domain_rating: RubricRating


class CareerObservation(BaseModel):
    category: Literal[
        "tenure",
        "career_progression",
        "role_change",
        "gap",
        "technology_consistency",
        "domain_change",
        "responsibility_growth",
    ]
    observation: str = Field(min_length=1, max_length=800)
    impact: Literal["positive", "none", "unclear"]
    recommendation: str | None = Field(default=None, max_length=500)
    evidence_chunk_ids: list[int] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def employment_gap_is_never_a_penalty(self) -> "CareerObservation":
        if self.category == "gap" and self.impact != "none":
            raise ValueError("Employment-gap observations must have impact='none'")
        return self


class CareerConsistencySpecialistOutput(EvidenceGroundedOutput):
    observations: list[CareerObservation] = Field(default_factory=list, max_length=30)
    progression_signal: Literal[
        "demonstrated",
        "stable",
        "varied",
        "unclear",
        "not_found",
    ]
