from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.screening.schemas import (
    ConfidenceLevel,
    EligibilityStatus,
    MatchStatus,
    Recommendation,
    RecruiterSummaryResponse,
)

HumanDecision = Literal["shortlist", "hold", "interview", "reject"]


class DecisionCreateRequest(BaseModel):
    decision: HumanDecision
    rationale: str = Field(min_length=1, max_length=2000)


class DecisionResponse(BaseModel):
    id: int
    run_id: int
    ai_recommendation: Recommendation
    hr_decision: HumanDecision
    rationale: str
    actor_user_id: int
    previous_decision_id: int | None
    redacted_at: datetime | None
    created_at: datetime


class ReviewCriterionSummary(BaseModel):
    criterion_result_id: int
    requirement_id: int
    requirement_type: str
    requirement_name: str
    is_required: bool
    weight: Decimal
    match_status: MatchStatus
    normalized_score: Decimal
    confidence_score: Decimal
    score_dimension: str
    configured_weight: Decimal
    evidence_count: int


class ReviewBoardItem(BaseModel):
    rank: int
    run_id: int
    candidate_id: int
    candidate_name: str
    document_id: int
    final_score: Decimal
    competitiveness_score: Decimal
    eligibility_status: EligibilityStatus | None
    must_have_met: int | None
    must_have_total: int | None
    critical_missing: list[str]
    unclear_requirements: list[str]
    strengths: list[str]
    recruiter_summary: RecruiterSummaryResponse | None = None
    confidence_score: Decimal
    confidence_level: ConfidenceLevel
    ai_recommendation: Recommendation
    hr_decision: HumanDecision | None
    decision_rationale: str | None
    decision_actor_user_id: int | None
    decision_created_at: datetime | None
    feedback_count: int
    completed_at: datetime
    criteria: list[ReviewCriterionSummary]


class ReviewBoardResponse(BaseModel):
    vacancy_id: int
    requirement_version_id: int
    requirement_version: int
    scoring_version: str
    items: list[ReviewBoardItem]
    total: int
    limit: int
    offset: int
