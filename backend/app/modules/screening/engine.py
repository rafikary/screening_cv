import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from app.core.settings import Settings
from app.models.parsing import CandidateProfile
from app.models.vacancy import VacancyRequirement
from app.modules.retrieval.schemas import CriterionEvidence, RetrievedEvidence
from app.modules.screening.providers import LLMEvaluationOutput

MatchStatus = str


@dataclass(frozen=True, slots=True)
class CriterionComputation:
    requirement: VacancyRequirement
    match_status: MatchStatus
    score: float
    maximum_score: float
    normalized_score: float
    confidence_score: float
    rule_score: float | None
    semantic_score: float | None
    llm_score: float | None
    reason: str
    evaluation_method: str
    evaluation_details: dict[str, object]
    evidence: tuple[RetrievedEvidence, ...]
    llm_selected_ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class ScreeningComputation:
    criteria: tuple[CriterionComputation, ...]
    final_score: float
    confidence_score: float
    confidence_level: str
    recommendation: str
    requires_manual_review: bool


def _normalize(value: str | None) -> str:
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^a-z0-9+#.]+", " ", normalized).strip()


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def _minimum_months(requirement: VacancyRequirement) -> float | None:
    if requirement.minimum_value is None:
        return None
    value = float(requirement.minimum_value)
    unit = _normalize(requirement.unit)
    if unit in {"year", "years", "tahun", "yr", "yrs"}:
        return value * 12
    if unit in {"month", "months", "bulan", "mo", "mos"}:
        return value
    return None


def _skill_rule_score(
    requirement: VacancyRequirement,
    profile: CandidateProfile,
) -> tuple[float, dict[str, object]]:
    target = _normalize(requirement.canonical_name or requirement.name)
    aliases = {target, _normalize(requirement.name)} - {""}
    matching = [
        skill
        for skill in profile.skills
        if _normalize(skill.canonical_name) in aliases
        or _normalize(skill.name) in aliases
    ]
    if not matching:
        return 0.0, {"structured_match": False}
    strongest = max(matching, key=lambda item: item.evidence_level)
    score = {1: 30.0, 2: 60.0, 3: 85.0, 4: 100.0}[strongest.evidence_level]
    minimum_months = _minimum_months(requirement)
    if minimum_months and strongest.experience_months is not None:
        score = min(score, _clamp(strongest.experience_months / minimum_months * 100))
    return score, {
        "structured_match": True,
        "skill_id": strongest.id,
        "evidence_level": strongest.evidence_level,
        "experience_months": strongest.experience_months,
    }


def _experience_rule_score(
    requirement: VacancyRequirement,
    profile: CandidateProfile,
) -> tuple[float, dict[str, object]]:
    minimum_months = _minimum_months(requirement)
    actual_months = profile.total_experience_months
    target = _normalize(requirement.canonical_name or requirement.name)
    if target and target not in {
        "experience",
        "work experience",
        "pengalaman",
        "pengalaman kerja",
    }:
        matching_skill = next(
            (
                skill
                for skill in profile.skills
                if target in {_normalize(skill.name), _normalize(skill.canonical_name)}
            ),
            None,
        )
        if matching_skill is not None and matching_skill.experience_months is not None:
            actual_months = matching_skill.experience_months
    if actual_months is None:
        return 0.0, {"actual_months": None, "minimum_months": minimum_months}
    if minimum_months is None or minimum_months <= 0:
        score = 100.0 if actual_months > 0 else 0.0
    else:
        score = _clamp(actual_months / minimum_months * 100)
    return score, {"actual_months": actual_months, "minimum_months": minimum_months}


_EDUCATION_LEVELS = {
    "high school": 1,
    "sma": 1,
    "smk": 1,
    "diploma": 2,
    "d3": 2,
    "associate": 2,
    "bachelor": 3,
    "bachelors": 3,
    "s1": 3,
    "sarjana": 3,
    "master": 4,
    "masters": 4,
    "s2": 4,
    "magister": 4,
    "doctorate": 5,
    "doctoral": 5,
    "phd": 5,
    "s3": 5,
}


def _education_rank(value: str | None) -> int | None:
    normalized = _normalize(value)
    ranks = [rank for alias, rank in _EDUCATION_LEVELS.items() if alias in normalized]
    return max(ranks, default=None)


def _education_rule_score(
    requirement: VacancyRequirement,
    profile: CandidateProfile,
) -> tuple[float, dict[str, object]]:
    expected = _education_rank(requirement.canonical_name or requirement.name)
    actual = _education_rank(profile.education_level)
    if expected is None or actual is None:
        return 0.0, {"expected_level": expected, "actual_level": actual}
    score = 100.0 if actual >= expected else _clamp(actual / expected * 100)
    return score, {"expected_level": expected, "actual_level": actual}


def rule_score(
    requirement: VacancyRequirement,
    profile: CandidateProfile,
) -> tuple[float | None, dict[str, object]]:
    if requirement.requirement_type == "skill":
        return _skill_rule_score(requirement, profile)
    if requirement.requirement_type == "experience":
        return _experience_rule_score(requirement, profile)
    if requirement.requirement_type == "education":
        return _education_rule_score(requirement, profile)
    return None, {"structured_rule": "not_applicable"}


def _semantic_score(evidence: tuple[RetrievedEvidence, ...]) -> float | None:
    scores = [item.dense_score for item in evidence if item.dense_score is not None]
    return _clamp(max(scores) * 100) if scores else None


def _combined_score(
    rule: float | None,
    semantic: float | None,
    llm: float | None,
    settings: Settings,
) -> float:
    components = (
        (rule, settings.screening_rule_weight),
        (semantic, settings.screening_semantic_weight),
        (llm, settings.screening_llm_weight),
    )
    available = [(value, weight) for value, weight in components if value is not None]
    weight_total = sum(weight for _, weight in available)
    if weight_total <= 0:
        return 0.0
    return _clamp(sum(value * weight for value, weight in available) / weight_total)


def _criterion_confidence(
    profile: CandidateProfile,
    evidence: tuple[RetrievedEvidence, ...],
    llm: LLMEvaluationOutput | None,
    requirement_type: str,
) -> tuple[float, dict[str, float]]:
    parse_quality = float(profile.parsed_document.parse_quality_score)
    extraction_quality = float(profile.extraction_quality_score)
    evidence_quality = (
        sum(item.evidence_strength / 3 * 100 for item in evidence) / len(evidence)
        if evidence
        else 0.0
    )
    retrieval_quality = max(
        (item.reranker_score * 100 for item in evidence), default=0.0
    )
    date_clarity = 100.0
    if requirement_type == "experience" and any(
        item.dates_ambiguous for item in profile.experiences
    ):
        date_clarity = 50.0
    llm_confidence = llm.confidence if llm is not None else 50.0
    signals = {
        "parse_quality": parse_quality,
        "extraction_quality": extraction_quality,
        "evidence_quality": evidence_quality,
        "retrieval_quality": retrieval_quality,
        "date_clarity": date_clarity,
        "llm_confidence": llm_confidence,
    }
    confidence = (
        parse_quality * 0.25
        + extraction_quality * 0.15
        + evidence_quality * 0.20
        + retrieval_quality * 0.20
        + date_clarity * 0.10
        + llm_confidence * 0.10
    )
    return _clamp(confidence), signals


def compute_criterion(
    requirement: VacancyRequirement,
    retrieval: CriterionEvidence,
    profile: CandidateProfile,
    llm: LLMEvaluationOutput | None,
    settings: Settings,
) -> CriterionComputation:
    evidence = tuple(retrieval.evidence)
    structured_score, rule_details = rule_score(requirement, profile)
    semantic = _semantic_score(evidence)
    grounded_llm = llm if evidence else None
    llm_score = (
        _clamp(grounded_llm.relevance_score * 0.6 + grounded_llm.depth_score * 0.4)
        if grounded_llm is not None
        else None
    )
    normalized = _combined_score(structured_score, semantic, llm_score, settings)
    if not evidence and structured_score is None:
        status = "not_found"
    elif grounded_llm is not None and grounded_llm.match_status in {
        "contradictory",
        "manual_review",
    }:
        status = grounded_llm.match_status
    elif normalized >= settings.screening_match_threshold:
        status = "matched"
    elif normalized >= settings.screening_partial_threshold:
        status = "partial"
    else:
        status = "not_found"

    confidence, confidence_signals = _criterion_confidence(
        profile,
        evidence,
        grounded_llm,
        requirement.requirement_type,
    )
    if status in {"contradictory", "manual_review"}:
        confidence = min(confidence, 59.99)
    weight = float(requirement.weight)
    selected_ids = frozenset(
        (grounded_llm.supporting_chunk_ids + grounded_llm.contradictory_chunk_ids)
        if grounded_llm
        else []
    )
    reason = (
        grounded_llm.reason
        if grounded_llm is not None
        else (
            "The result was calculated from the structured candidate profile; "
            "no supporting retrieval chunks were found."
            if not evidence and structured_score is not None
            else (
                "No supporting CV evidence was retrieved."
                if not evidence
                else "The result was calculated from structured profile and retrieval signals."
            )
        )
    )
    methods = [
        name
        for name, value in (
            ("rule", structured_score),
            ("semantic", semantic),
            ("llm", llm_score),
        )
        if value is not None
    ]
    return CriterionComputation(
        requirement=requirement,
        match_status=status,
        score=normalized * weight / 100,
        maximum_score=weight,
        normalized_score=normalized,
        confidence_score=confidence,
        rule_score=structured_score,
        semantic_score=semantic,
        llm_score=llm_score,
        reason=reason,
        evaluation_method="+".join(methods) or "none",
        evaluation_details={
            "rule": rule_details,
            "confidence_signals": confidence_signals,
            "llm_match_status": grounded_llm.match_status if grounded_llm else None,
        },
        evidence=evidence,
        llm_selected_ids=selected_ids,
    )


def compute_screening(
    criteria: tuple[CriterionComputation, ...],
    settings: Settings,
) -> ScreeningComputation:
    maximum = sum(item.maximum_score for item in criteria)
    final_score = (
        _clamp(sum(item.score for item in criteria) / maximum * 100) if maximum else 0.0
    )
    confidence = (
        sum(item.confidence_score * item.maximum_score for item in criteria) / maximum
        if maximum
        else 0.0
    )
    has_manual_signal = any(
        item.match_status in {"contradictory", "manual_review"} for item in criteria
    )
    requires_manual_review = (
        has_manual_signal or confidence < settings.screening_confidence_low
    )
    if requires_manual_review:
        confidence_level = "manual_review_required"
        recommendation = "manual_review"
    else:
        if confidence >= settings.screening_confidence_high:
            confidence_level = "high"
        elif confidence >= settings.screening_confidence_medium:
            confidence_level = "medium"
        else:
            confidence_level = "low"
        if final_score >= settings.screening_recommendation_strong:
            recommendation = "strong_match"
        elif final_score >= settings.screening_recommendation_good:
            recommendation = "good_match"
        elif final_score >= settings.screening_recommendation_possible:
            recommendation = "possible_match"
        else:
            recommendation = "low_match"
        if any(
            item.requirement.is_required and item.match_status == "not_found"
            for item in criteria
        ) and recommendation in {"strong_match", "good_match"}:
            recommendation = "possible_match"
    return ScreeningComputation(
        criteria=criteria,
        final_score=final_score,
        confidence_score=_clamp(confidence),
        confidence_level=confidence_level,
        recommendation=recommendation,
        requires_manual_review=requires_manual_review,
    )


def as_decimal(value: float) -> Decimal:
    return Decimal(str(round(value, 2)))
