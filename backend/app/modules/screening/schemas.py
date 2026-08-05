from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ScreeningStatus = Literal[
    "queued", "processing", "completed", "manual_review", "failed", "cancelled"
]
MatchStatus = Literal[
    "matched", "partial", "not_found", "contradictory", "manual_review"
]
ConfidenceLevel = Literal["high", "medium", "low", "manual_review_required"]
Recommendation = Literal[
    "strong_match", "good_match", "possible_match", "low_match", "manual_review"
]
EligibilityStatus = Literal["eligible", "needs_review", "not_eligible"]
EvidenceStrengthLabel = Literal["weak", "moderate", "strong"]
SmartMatchStatus = Literal[
    "queued",
    "processing",
    "completed",
    "completed_with_failures",
    "no_published_vacancies",
]


class ScreeningCandidateInput(BaseModel):
    candidate_id: int = Field(gt=0)
    document_id: int = Field(gt=0)


class ScreeningCreateRequest(BaseModel):
    candidates: list[ScreeningCandidateInput] = Field(min_length=1, max_length=500)
    evidence_top_k: int | None = Field(default=None, ge=1, le=10)

    @field_validator("candidates")
    @classmethod
    def candidates_must_be_unique(
        cls,
        value: list[ScreeningCandidateInput],
    ) -> list[ScreeningCandidateInput]:
        identities = {(item.candidate_id, item.document_id) for item in value}
        if len(identities) != len(value):
            raise ValueError("candidate and document pairs must be unique")
        return value


class ScreeningEnqueueItem(BaseModel):
    run_id: int
    candidate_id: int
    document_id: int
    status: ScreeningStatus
    deduplicated: bool


class ScreeningBatchResponse(BaseModel):
    vacancy_id: int
    requirement_version_id: int
    requirement_version: int
    queued_count: int
    deduplicated_count: int
    runs: list[ScreeningEnqueueItem]


class ScreeningEvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_chunk_id: int | None
    source_page: int
    end_page: int | None
    section: str
    evidence_type: str
    strength: EvidenceStrengthLabel
    quoted_text: str | None
    matched_by: list[str]
    dense_score: Decimal | None
    keyword_score: Decimal | None
    retrieval_score: Decimal
    reranker_score: Decimal
    evidence_strength: int
    rank: int
    llm_selected: bool
    redacted_at: datetime | None


class ScreeningCriterionResponse(BaseModel):
    id: int
    requirement_id: int
    requirement_type: str
    requirement_name: str
    is_required: bool
    weight: Decimal
    match_status: MatchStatus
    score: Decimal
    maximum_score: Decimal
    normalized_score: Decimal
    confidence_score: Decimal
    rule_score: Decimal | None
    semantic_score: Decimal | None
    llm_score: Decimal | None
    rubric_rating: int | None
    score_dimension: str
    configured_weight: Decimal
    reason: str
    missing_information: list[str]
    evaluation_method: str
    specialist_name: str | None
    specialist_version: str | None
    specialist_analysis: dict[str, object]
    evidence: list[ScreeningEvidenceResponse] = Field(default_factory=list)


class RecruiterCandidateSummary(BaseModel):
    final_score: Decimal
    competitiveness_score: Decimal
    eligibility: EligibilityStatus
    recommendation: Recommendation
    confidence: Decimal


class RecruiterStrongMatch(BaseModel):
    requirement_id: int
    requirement: str
    evidence: str | None


class RecruiterGap(BaseModel):
    requirement_id: int
    requirement: str
    status: MatchStatus
    evidence: str | None


class RecruiterSummaryResponse(BaseModel):
    schema_version: Literal["recruiter-summary-v1"]
    candidate_summary: RecruiterCandidateSummary
    category_scores: dict[str, Decimal]
    strong_matches: list[RecruiterStrongMatch]
    gaps: list[RecruiterGap]
    unknowns: list[str]
    interview_questions: list[str]
    decision_explanation: str


class ScreeningRunResponse(BaseModel):
    id: int
    vacancy_id: int
    candidate_id: int
    document_id: int
    requirement_version_id: int
    requirement_version: int
    document_generation: int
    document_index_id: int | None
    index_version: int
    status: ScreeningStatus
    progress: int
    attempt_count: int
    max_attempts: int
    failure_code: str | None
    final_score: Decimal | None
    competitiveness_score: Decimal | None
    eligibility_status: EligibilityStatus | None
    must_have_met: int | None
    must_have_total: int | None
    critical_missing: list[str]
    unclear_requirements: list[str]
    strengths: list[str]
    confidence_score: Decimal | None
    confidence_details: dict[str, object]
    confidence_level: ConfidenceLevel | None
    recommendation: Recommendation | None
    scoring_version: str
    rule_version: str
    semantic_version: str
    confidence_version: str
    retrieval_version: str
    query_version: str
    reranker_version: str
    prompt_version: str
    embedding_provider: str
    embedding_model: str
    evaluator_provider: str
    evaluator_model: str
    orchestrator_version: str | None
    critic_version: str | None
    evidence_critic: dict[str, object]
    scoring_profile: str | None
    scoring_dimensions: dict[str, object]
    recruiter_summary: RecruiterSummaryResponse | None
    orchestration_details: dict[str, object]
    retry_of_run_id: int | None
    source_deleted_at: datetime | None
    available_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    criteria: list[ScreeningCriterionResponse] = Field(default_factory=list)


class ScreeningEvidenceListResponse(BaseModel):
    run_id: int
    source_deleted_at: datetime | None
    criteria: list[ScreeningCriterionResponse]


class ScreeningRunSummary(BaseModel):
    id: int
    vacancy_id: int
    document_id: int
    requirement_version_id: int
    requirement_version: int
    status: ScreeningStatus
    progress: int
    final_score: Decimal | None
    competitiveness_score: Decimal | None
    eligibility_status: EligibilityStatus | None
    confidence_score: Decimal | None
    confidence_level: ConfidenceLevel | None
    recommendation: Recommendation | None
    scoring_version: str
    retry_of_run_id: int | None
    source_deleted_at: datetime | None
    created_at: datetime
    completed_at: datetime | None


class CandidateScreeningHistoryResponse(BaseModel):
    candidate_id: int
    items: list[ScreeningRunSummary]
    total: int
    limit: int
    offset: int


class CandidateSmartMatchItem(BaseModel):
    vacancy_id: int
    vacancy_title: str
    run_id: int
    status: ScreeningStatus
    progress: int
    final_score: Decimal | None
    competitiveness_score: Decimal | None
    eligibility_status: EligibilityStatus | None
    confidence_score: Decimal | None
    confidence_level: ConfidenceLevel | None
    recommendation: Recommendation | None


class CandidateSmartMatchResponse(BaseModel):
    candidate_id: int
    document_id: int
    status: SmartMatchStatus
    progress: int
    total_jobs: int
    completed_jobs: int
    best_match: CandidateSmartMatchItem | None
    matches: list[CandidateSmartMatchItem]


class ScreeningRankingItem(BaseModel):
    rank: int
    run_id: int
    candidate_id: int
    candidate_name: str
    document_id: int
    final_score: Decimal
    competitiveness_score: Decimal
    eligibility_status: EligibilityStatus | None
    confidence_score: Decimal
    confidence_level: ConfidenceLevel
    recommendation: Recommendation
    completed_at: datetime


class ScreeningRankingResponse(BaseModel):
    vacancy_id: int
    requirement_version_id: int
    requirement_version: int
    scoring_version: str
    items: list[ScreeningRankingItem]
