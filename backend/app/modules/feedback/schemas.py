from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, JsonValue, model_validator

from app.modules.reviews.schemas import HumanDecision
from app.modules.screening.schemas import (
    ConfidenceLevel,
    EligibilityStatus,
    MatchStatus,
    Recommendation,
)

FeedbackType = Literal[
    "extraction_correction",
    "match_correction",
    "evidence_correction",
    "score_correction",
    "ranking_correction",
]


class FeedbackCreateRequest(BaseModel):
    feedback_type: FeedbackType
    criterion_result_id: int | None = Field(default=None, gt=0)
    evidence_id: int | None = Field(default=None, gt=0)
    field_name: str = Field(min_length=1, max_length=120)
    original_value: JsonValue
    corrected_value: JsonValue
    comment: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def validate_feedback_target_and_value(self) -> "FeedbackCreateRequest":
        criterion_types = {
            "match_correction",
            "evidence_correction",
            "score_correction",
        }
        if self.feedback_type in criterion_types and self.criterion_result_id is None:
            raise ValueError("criterion_result_id is required for criterion feedback")
        if self.evidence_id is not None and self.criterion_result_id is None:
            raise ValueError("evidence_id requires criterion_result_id")
        if self.feedback_type == "match_correction" and self.corrected_value not in {
            "matched",
            "partial",
            "not_found",
            "contradictory",
            "manual_review",
        }:
            raise ValueError("corrected match status is invalid")
        if self.feedback_type == "score_correction" and (
            isinstance(self.corrected_value, bool)
            or not isinstance(self.corrected_value, (int, float))
            or not 0 <= self.corrected_value <= 100
        ):
            raise ValueError("corrected score must be between 0 and 100")
        if self.feedback_type == "ranking_correction" and (
            isinstance(self.corrected_value, bool)
            or not isinstance(self.corrected_value, int)
            or self.corrected_value <= 0
        ):
            raise ValueError("corrected ranking must be a positive integer")
        return self


class FeedbackResponse(BaseModel):
    id: int
    run_id: int
    criterion_result_id: int | None
    evidence_id: int | None
    actor_user_id: int
    feedback_type: FeedbackType
    field_name: str
    original_value: JsonValue
    corrected_value: JsonValue
    comment: str
    redacted_at: datetime | None
    created_at: datetime


class FeedbackListResponse(BaseModel):
    run_id: int
    items: list[FeedbackResponse]
    total: int
    limit: int
    offset: int


class EvaluationExportCriterion(BaseModel):
    requirement_ref: str
    requirement_type: str
    is_required: bool
    weight: Decimal
    score_dimension: str
    configured_weight: Decimal
    ai_match_status: MatchStatus
    ai_normalized_score: Decimal
    ai_confidence_score: Decimal
    evidence_count: int
    evidence_strengths: list[int]


class EvaluationExportFeedback(BaseModel):
    feedback_type: FeedbackType
    field_name: str
    corrected_value: JsonValue


class EvaluationExportItem(BaseModel):
    run_ref: str
    candidate_ref: str
    final_score: Decimal
    competitiveness_score: Decimal
    eligibility_status: EligibilityStatus | None
    must_have_met: int | None
    must_have_total: int | None
    critical_missing: list[str]
    unclear_requirements: list[str]
    strengths: list[str]
    confidence_score: Decimal
    confidence_details: dict[str, JsonValue]
    confidence_level: ConfidenceLevel
    ai_recommendation: Recommendation
    hr_decision: HumanDecision | None
    scoring_version: str
    scoring_profile: str | None
    scoring_dimensions: dict[str, JsonValue]
    retrieval_version: str
    prompt_version: str
    evaluator_provider: str
    evaluator_model: str
    critic_version: str | None
    evidence_critic: dict[str, JsonValue]
    recruiter_summary: dict[str, JsonValue]
    criteria: list[EvaluationExportCriterion]
    feedback: list[EvaluationExportFeedback]


class EvaluationExportResponse(BaseModel):
    schema_version: Literal["screening-evaluation-export-v1"]
    vacancy_ref: str
    generated_at: datetime
    items: list[EvaluationExportItem]
    total: int
    limit: int
    offset: int
