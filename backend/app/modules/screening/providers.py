from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PrivateAttr, model_validator

EvaluatorMatchStatus = Literal[
    "matched", "partial", "not_found", "contradictory", "manual_review"
]
EvidenceStrength = Literal["weak", "moderate", "strong"]
RubricRating = Annotated[int, Field(ge=0, le=5)]

RATING_TO_SCORE: dict[int, float] = {
    0: 0.0,
    1: 25.0,
    2: 50.0,
    3: 75.0,
    4: 90.0,
    5: 100.0,
}


def rating_to_score(rating: int) -> float:
    try:
        return RATING_TO_SCORE[rating]
    except KeyError as exc:
        raise ValueError("Rating must be between 0 and 5") from exc


class EvaluationEvidenceReference(BaseModel):
    chunk_id: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=4000)
    source_section: str = Field(min_length=1, max_length=160)
    page: int = Field(ge=1)
    evidence_type: str = Field(min_length=1, max_length=120)
    strength: EvidenceStrength


class EvidenceGroundedOutput(BaseModel):
    requirement: str = Field(min_length=1, max_length=500)
    match_status: EvaluatorMatchStatus
    evidence: list[EvaluationEvidenceReference] = Field(
        default_factory=list, max_length=10
    )
    contradictory_evidence: list[EvaluationEvidenceReference] = Field(
        default_factory=list, max_length=10
    )
    confidence: float = Field(ge=0, le=100)
    reason: str = Field(min_length=1, max_length=1200)
    missing_information: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def normalize_fractional_confidence(self) -> "EvidenceGroundedOutput":
        if self.confidence <= 1:
            self.confidence *= 100
        return self

    @property
    def supporting_chunk_ids(self) -> list[int]:
        return list(dict.fromkeys(item.chunk_id for item in self.evidence))

    @property
    def contradictory_chunk_ids(self) -> list[int]:
        return list(
            dict.fromkeys(item.chunk_id for item in self.contradictory_evidence)
        )


class ScoredEvaluationOutput(EvidenceGroundedOutput):
    rating: RubricRating

    @property
    def score(self) -> float:
        return rating_to_score(self.rating)


class LLMEvaluationOutput(ScoredEvaluationOutput):
    _specialist_name: str = PrivateAttr(default="generic_evaluator")
    _specialist_version: str = PrivateAttr(default="generic-v1")
    _specialist_details: dict[str, object] = PrivateAttr(default_factory=dict)

    def attach_specialist_provenance(
        self,
        *,
        name: str,
        version: str,
        details: dict[str, object],
    ) -> "LLMEvaluationOutput":
        self._specialist_name = name
        self._specialist_version = version
        self._specialist_details = details
        return self

    @property
    def specialist_name(self) -> str:
        return self._specialist_name

    @property
    def specialist_version(self) -> str:
        return self._specialist_version

    @property
    def specialist_details(self) -> dict[str, object]:
        return self._specialist_details


@dataclass(frozen=True, slots=True)
class EvaluationEvidence:
    chunk_id: int
    page: int
    section: str
    text: str
    evidence_type: str = "retrieved_cv_chunk"
    strength: EvidenceStrength = "moderate"


@dataclass(frozen=True, slots=True)
class EvaluationRequest:
    requirement_type: str
    requirement_name: str
    requirement_description: str | None
    minimum_value: str | None
    unit: str | None
    evidence: tuple[EvaluationEvidence, ...]
    requirement_id: int | None = None
    is_required: bool = False
    critic_feedback: tuple[str, ...] = ()


CriticIssueType = Literal[
    "unsupported_score",
    "fabricated_claim",
    "duration_miscalculation",
    "irrelevant_evidence",
    "duplicate_evidence",
    "missing_as_failure",
    "must_have_omitted",
]


class EvidenceCriticIssue(BaseModel):
    requirement_id: int = Field(gt=0)
    specialist_name: str = Field(min_length=1, max_length=120)
    issue_type: CriticIssueType
    reason: str = Field(min_length=1, max_length=1000)
    recommended_max_rating: RubricRating | None = None
    evidence_chunk_ids: list[int] = Field(default_factory=list, max_length=10)


class EvidenceCriticOutput(BaseModel):
    validation_status: Literal["passed", "revision_required"]
    issues: list[EvidenceCriticIssue] = Field(default_factory=list, max_length=100)
    summary: str = Field(min_length=1, max_length=1200)

    @model_validator(mode="after")
    def status_matches_issues(self) -> "EvidenceCriticOutput":
        expected = "revision_required" if self.issues else "passed"
        if self.validation_status != expected:
            raise ValueError("Critic validation status must match the issue list")
        return self


@dataclass(frozen=True, slots=True)
class EvidenceCriticCriterionInput:
    request: EvaluationRequest
    result: LLMEvaluationOutput


@dataclass(frozen=True, slots=True)
class EvidenceCriticRequest:
    criteria: tuple[EvidenceCriticCriterionInput, ...]


class FinalCriterionInput(BaseModel):
    requirement_name: str
    requirement_type: str
    is_required: bool
    match_status: EvaluatorMatchStatus
    normalized_score: float = Field(ge=0, le=100)
    confidence_score: float = Field(ge=0, le=100)
    reason: str


class FinalDecisionRequest(BaseModel):
    deterministic_score: float = Field(ge=0, le=100)
    deterministic_confidence: float = Field(ge=0, le=100)
    deterministic_recommendation: Literal[
        "strong_match",
        "good_match",
        "possible_match",
        "low_match",
        "manual_review",
    ]
    criteria: list[FinalCriterionInput]


class FinalDecisionOutput(BaseModel):
    recommendation: Literal[
        "strong_match",
        "good_match",
        "possible_match",
        "low_match",
        "manual_review",
    ]
    confidence: float = Field(ge=0, le=100)
    requires_manual_review: bool
    reason: str = Field(min_length=1, max_length=1500)
    strengths: list[str] = Field(default_factory=list, max_length=10)
    gaps: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def normalize_fractional_confidence(self) -> "FinalDecisionOutput":
        if self.confidence <= 1:
            self.confidence *= 100
        return self


class EvaluatorProcessingError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


class ScreeningEvaluator(ABC):
    provider_name: str

    @abstractmethod
    async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
        raise NotImplementedError

    async def finalize(
        self,
        request: FinalDecisionRequest,
    ) -> FinalDecisionOutput | None:
        return None

    async def critique(
        self,
        request: EvidenceCriticRequest,
    ) -> EvidenceCriticOutput | None:
        return None

    async def aclose(self) -> None:
        return None


def validate_grounding(
    result: EvidenceGroundedOutput,
    evidence: tuple[EvaluationEvidence, ...],
    *,
    requirement: str | None = None,
) -> None:
    if requirement is not None and result.requirement != requirement:
        raise EvaluatorProcessingError(
            "screening_evaluator_requirement_mismatch",
            "The screening evaluator returned a different requirement",
            retryable=True,
        )

    allowed = {item.chunk_id: item for item in evidence}
    cited = [*result.evidence, *result.contradictory_evidence]
    for reference in cited:
        source = allowed.get(reference.chunk_id)
        if source is None:
            raise EvaluatorProcessingError(
                "screening_evaluator_invalid_citation",
                "The screening evaluator cited evidence outside the supplied context",
                retryable=True,
            )
        if (
            reference.text not in source.text
            or reference.source_section != source.section
            or reference.page != source.page
            or reference.evidence_type != source.evidence_type
            or reference.strength != source.strength
        ):
            raise EvaluatorProcessingError(
                "screening_evaluator_evidence_mismatch",
                "The screening evaluator changed the supplied evidence metadata",
                retryable=True,
            )

    if result.match_status in {"matched", "partial"} and not result.evidence:
        raise EvaluatorProcessingError(
            "screening_evaluator_missing_citation",
            "The screening evaluator did not cite supporting evidence",
            retryable=True,
        )
    if result.match_status == "not_found" and cited:
        raise EvaluatorProcessingError(
            "screening_evaluator_invalid_citation",
            "The screening evaluator returned inconsistent citations",
            retryable=True,
        )
    if isinstance(result, ScoredEvaluationOutput):
        if not result.evidence and result.rating != 0:
            raise EvaluatorProcessingError(
                "screening_evaluator_unsupported_rating",
                "The screening evaluator assigned a rating without supporting evidence",
                retryable=True,
            )
        if result.rating == 0 and result.match_status in {"matched", "partial"}:
            raise EvaluatorProcessingError(
                "screening_evaluator_inconsistent_rating",
                "The screening evaluator returned an inconsistent rating",
                retryable=True,
            )
