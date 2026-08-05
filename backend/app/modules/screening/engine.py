import re
import unicodedata
from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, Decimal

from app.core.settings import Settings
from app.models.parsing import CandidateProfile
from app.models.vacancy import VacancyRequirement
from app.modules.retrieval.schemas import CriterionEvidence, RetrievedEvidence
from app.modules.screening.providers import FinalDecisionOutput, LLMEvaluationOutput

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
    rubric_rating: int | None
    score_dimension: str
    configured_weight: float
    reason: str
    missing_information: tuple[str, ...]
    evaluation_method: str
    evaluation_details: dict[str, object]
    evidence: tuple[RetrievedEvidence, ...]
    llm_selected_ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class ScreeningComputation:
    criteria: tuple[CriterionComputation, ...]
    final_score: float
    competitiveness_score: float
    eligibility_status: str
    must_have_met: int
    must_have_total: int
    critical_missing: tuple[str, ...]
    unclear_requirements: tuple[str, ...]
    strengths: tuple[str, ...]
    scoring_profile: str
    scoring_dimensions: dict[str, object]
    category_scores: dict[str, float]
    confidence_score: float
    confidence_details: dict[str, object]
    confidence_level: str
    recommendation: str
    requires_manual_review: bool


@dataclass(frozen=True, slots=True)
class RoleWeightPlan:
    profile: str
    template_weights: dict[str, float]
    effective_dimension_weights: dict[str, float]
    requirement_dimensions: dict[int, str]
    requirement_weights: dict[int, float]


ROLE_SCORING_PROFILE_VERSION = "role-scoring-profiles-v1"

_ROLE_PROFILES: dict[str, dict[str, float]] = {
    "software_engineering": {
        "skills": 30.0,
        "experience": 30.0,
        "architecture": 15.0,
        "achievement": 10.0,
        "domain": 10.0,
        "education": 5.0,
    },
    "project_management": {
        "project_delivery": 25.0,
        "stakeholder_management": 20.0,
        "leadership": 15.0,
        "planning": 15.0,
        "risk_management": 10.0,
        "domain": 10.0,
        "education": 5.0,
    },
    "machine_learning": {
        "ml_engineering": 25.0,
        "software_engineering": 20.0,
        "production_ml": 20.0,
        "experience": 20.0,
        "achievement": 10.0,
        "education": 5.0,
    },
    "general": {
        "skills": 25.0,
        "experience": 25.0,
        "responsibility": 15.0,
        "achievement": 10.0,
        "domain": 10.0,
        "education": 10.0,
        "other": 5.0,
    },
}


def _normalize(value: str | None) -> str:
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^a-z0-9+#.]+", " ", normalized).strip()


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def resolve_role_scoring_profile(title: str, description: str = "") -> str:
    role_text = _normalize(f"{title} {description}")
    if re.search(
        r"\b(machine learning|ml engineer|mlops|data scientist|ai engineer)\b",
        role_text,
    ):
        return "machine_learning"
    if re.search(
        r"\b(project manager|program manager|delivery manager|scrum master|project lead)\b",
        role_text,
    ):
        return "project_management"
    if re.search(
        r"\b(full ?stack|backend|front ?end|software|web|platform|devops|site reliability|sre)\b",
        role_text,
    ):
        return "software_engineering"
    return "general"


def _requirement_text(requirement: VacancyRequirement) -> str:
    return _normalize(
        " ".join(
            value
            for value in (
                requirement.name,
                requirement.canonical_name,
                requirement.description,
            )
            if value
        )
    )


def _software_dimension(requirement: VacancyRequirement, text: str) -> str:
    requirement_type = requirement.requirement_type
    if requirement_type in {"language", "location", "availability"}:
        return "eligibility_only"
    if requirement_type in {"education", "certification"}:
        return "education"
    if requirement_type == "achievement":
        return "achievement"
    if requirement_type == "domain_knowledge":
        return "domain"
    if requirement_type == "experience":
        return "experience"
    if re.search(
        r"\b(architecture|system design|distributed|scalab|security|reliability|design pattern)\b",
        text,
    ):
        return "architecture"
    return "skills"


def _project_management_dimension(
    requirement: VacancyRequirement,
    text: str,
) -> str:
    requirement_type = requirement.requirement_type
    if requirement_type in {"language", "location", "availability"}:
        return "eligibility_only"
    if requirement_type in {"education", "certification"}:
        return "education"
    if requirement_type == "domain_knowledge":
        return "domain"
    if re.search(r"\b(stakeholder|client|customer|communication|vendor)\b", text):
        return "stakeholder_management"
    if re.search(r"\b(leadership|lead team|mentor|people management|coach)\b", text):
        return "leadership"
    if re.search(r"\b(risk|mitigation|dependency|issue management)\b", text):
        return "risk_management"
    if re.search(r"\b(plan|planning|roadmap|schedule|scope|estimate|budget)\b", text):
        return "planning"
    return "project_delivery"


def _machine_learning_dimension(
    requirement: VacancyRequirement,
    text: str,
) -> str:
    requirement_type = requirement.requirement_type
    if requirement_type in {"language", "location", "availability"}:
        return "eligibility_only"
    if requirement_type in {"education", "certification"}:
        return "education"
    if requirement_type == "achievement":
        return "achievement"
    if requirement_type == "experience":
        return "experience"
    if re.search(
        r"\b(mlops|production ml|model serving|deployment|monitoring|drift|feature store|kubernetes|docker)\b",
        text,
    ):
        return "production_ml"
    if re.search(
        r"\b(api|backend|software engineering|testing|database|distributed|python|java|go)\b",
        text,
    ) and not re.search(
        r"\b(machine learning|deep learning|model|pytorch|tensorflow|nlp|computer vision)\b",
        text,
    ):
        return "software_engineering"
    return "ml_engineering"


def _general_dimension(requirement: VacancyRequirement, _text: str) -> str:
    return {
        "skill": "skills",
        "experience": "experience",
        "responsibility": "responsibility",
        "achievement": "achievement",
        "domain_knowledge": "domain",
        "education": "education",
        "certification": "education",
    }.get(requirement.requirement_type, "other")


def requirement_score_dimension(
    requirement: VacancyRequirement,
    profile: str,
) -> str:
    text = _requirement_text(requirement)
    if profile == "software_engineering":
        return _software_dimension(requirement, text)
    if profile == "project_management":
        return _project_management_dimension(requirement, text)
    if profile == "machine_learning":
        return _machine_learning_dimension(requirement, text)
    return _general_dimension(requirement, text)


def _allocate_percentage_points(raw_weights: list[float]) -> list[float]:
    if not raw_weights:
        return []
    total = sum(max(weight, 0.0) for weight in raw_weights)
    if total <= 0:
        raw_weights = [1.0] * len(raw_weights)
        total = float(len(raw_weights))
    quotas = [Decimal(str(max(weight, 0.0) / total * 10_000)) for weight in raw_weights]
    points = [int(quota.to_integral_value(rounding=ROUND_DOWN)) for quota in quotas]
    remaining = 10_000 - sum(points)
    order = sorted(
        range(len(quotas)),
        key=lambda index: (quotas[index] - points[index], -index),
        reverse=True,
    )
    for index in order[:remaining]:
        points[index] += 1
    return [point / 100 for point in points]


def build_role_weight_plan(
    criteria: tuple[CriterionComputation, ...],
    *,
    vacancy_title: str,
    vacancy_description: str = "",
) -> RoleWeightPlan:
    profile = resolve_role_scoring_profile(vacancy_title, vacancy_description)
    template = dict(_ROLE_PROFILES[profile])
    dimensions = {
        item.requirement.id: requirement_score_dimension(item.requirement, profile)
        for item in criteria
    }
    grouped: dict[str, list[CriterionComputation]] = {}
    for item in criteria:
        grouped.setdefault(dimensions[item.requirement.id], []).append(item)

    raw_requirement_weights: list[float] = []
    active_template_total = sum(
        template.get(dimension, 0.0)
        for dimension in grouped
        if template.get(dimension, 0.0) > 0
    )
    use_equal_fallback = active_template_total <= 0
    for item in criteria:
        dimension = dimensions[item.requirement.id]
        siblings = grouped[dimension]
        dimension_weight = (
            1.0
            if use_equal_fallback
            else template.get(dimension, 0.0) / active_template_total
        )
        sibling_total = sum(
            max(float(sibling.requirement.weight), 0.0) for sibling in siblings
        )
        within_dimension = (
            max(float(item.requirement.weight), 0.0) / sibling_total
            if sibling_total > 0
            else 1.0 / len(siblings)
        )
        raw_requirement_weights.append(dimension_weight * within_dimension)

    allocated = _allocate_percentage_points(raw_requirement_weights)
    requirement_weights = {
        item.requirement.id: weight
        for item, weight in zip(criteria, allocated, strict=True)
    }
    effective_dimension_weights: dict[str, float] = {}
    for requirement_id, dimension in dimensions.items():
        effective_dimension_weights[dimension] = (
            effective_dimension_weights.get(dimension, 0.0)
            + requirement_weights[requirement_id]
        )
    return RoleWeightPlan(
        profile=profile,
        template_weights=template,
        effective_dimension_weights=effective_dimension_weights,
        requirement_dimensions=dimensions,
        requirement_weights=requirement_weights,
    )


def apply_role_weight_plan(
    criteria: tuple[CriterionComputation, ...],
    plan: RoleWeightPlan,
) -> tuple[CriterionComputation, ...]:
    return tuple(
        replace(
            item,
            score_dimension=plan.requirement_dimensions[item.requirement.id],
            maximum_score=plan.requirement_weights[item.requirement.id],
            score=(
                item.normalized_score
                * plan.requirement_weights[item.requirement.id]
                / 100
            ),
            evaluation_details={
                **item.evaluation_details,
                "role_weighting": {
                    "profile": plan.profile,
                    "profile_version": ROLE_SCORING_PROFILE_VERSION,
                    "dimension": plan.requirement_dimensions[item.requirement.id],
                    "configured_weight": item.configured_weight,
                    "effective_weight": plan.requirement_weights[item.requirement.id],
                },
            },
        )
        for item in criteria
    )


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
) -> tuple[float | None, dict[str, object]]:
    expected = _education_rank(requirement.canonical_name or requirement.name)
    actual = _education_rank(profile.education_level)
    if expected is None or actual is None:
        return None, {
            "expected_level": expected,
            "actual_level": actual,
            "structured_match": "unknown",
        }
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
    if not evidence:
        structured_score = None
        rule_details = {
            **rule_details,
            "ignored_without_evidence": True,
        }
    semantic = _semantic_score(evidence)
    grounded_llm = (
        llm
        if evidence
        or (
            llm is not None
            and llm.rating == 0
            and llm.match_status == "not_found"
            and not llm.evidence
            and not llm.contradictory_evidence
        )
        else None
    )
    llm_score = grounded_llm.score if grounded_llm is not None else None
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
        else "No supporting CV evidence was retrieved."
        if not evidence
        else "The result was calculated from structured profile and retrieval signals."
    )
    missing_information = tuple(
        grounded_llm.missing_information
        if grounded_llm is not None
        else (["No supporting CV evidence was retrieved."] if not evidence else [])
    )
    rubric_rating = (
        grounded_llm.rating if grounded_llm is not None else 0 if not evidence else None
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
        rubric_rating=rubric_rating,
        score_dimension=requirement.requirement_type,
        configured_weight=weight,
        reason=reason,
        missing_information=missing_information,
        evaluation_method="+".join(methods) or "none",
        evaluation_details={
            "rule": rule_details,
            "confidence_signals": confidence_signals,
            "llm_match_status": grounded_llm.match_status if grounded_llm else None,
            "rubric_rating": rubric_rating,
            "rating_score": grounded_llm.score
            if grounded_llm
            else 0.0
            if not evidence
            else None,
            "missing_information": list(missing_information),
            "specialist_name": grounded_llm.specialist_name if grounded_llm else None,
            "specialist_version": grounded_llm.specialist_version
            if grounded_llm
            else None,
            "specialist": grounded_llm.specialist_details if grounded_llm else {},
        },
        evidence=evidence,
        llm_selected_ids=selected_ids,
    )


def _compute_eligibility(
    criteria: tuple[CriterionComputation, ...],
) -> tuple[str, int, int, tuple[str, ...], tuple[str, ...]]:
    required = [
        item
        for item in criteria
        if item.requirement.is_required and item.requirement.requirement_type != "skill"
    ]
    met = [item for item in required if item.match_status == "matched"]
    critical_missing = tuple(
        item.requirement.name for item in required if item.match_status == "not_found"
    )
    unclear = tuple(
        item.requirement.name
        for item in required
        if item.match_status in {"partial", "contradictory", "manual_review"}
    )
    status = (
        "not_eligible"
        if critical_missing
        else "needs_review"
        if unclear
        else "eligible"
    )
    return status, len(met), len(required), critical_missing, unclear


def _confidence_factors(
    criteria: tuple[CriterionComputation, ...],
) -> tuple[float, dict[str, object]]:
    criteria = tuple(
        item
        for item in criteria
        if not (
            item.requirement.requirement_type == "skill"
            and item.match_status == "not_found"
        )
    )
    if not criteria:
        factors = {
            "evidence_coverage": 0.0,
            "evidence_quality": 0.0,
            "date_clarity": 0.0,
            "consistency": 0.0,
            "impact_clarity": 0.0,
            "information_completeness": 0.0,
        }
        return 0.0, {"factors": factors, "weights": {}}

    evidence_coverage = (
        sum(bool(item.evidence) for item in criteria) / len(criteria) * 100
    )
    evidence_quality_values = [
        (
            evidence.evidence_strength / 3 * 100 * 0.6
            + evidence.reranker_score * 100 * 0.4
        )
        for item in criteria
        for evidence in item.evidence
    ]
    evidence_quality = (
        sum(evidence_quality_values) / len(evidence_quality_values)
        if evidence_quality_values
        else 0.0
    )
    experience_criteria = [
        item for item in criteria if item.requirement.requirement_type == "experience"
    ]
    date_clarity_values: list[float] = []
    for item in experience_criteria:
        signals = item.evaluation_details.get("confidence_signals")
        value = signals.get("date_clarity") if isinstance(signals, dict) else None
        if isinstance(value, int | float):
            date_clarity_values.append(float(value))
    date_clarity = (
        sum(date_clarity_values) / len(date_clarity_values)
        if date_clarity_values
        else 100.0
    )

    consistency_values: list[float] = []
    for item in criteria:
        status_consistency = (
            0.0
            if item.match_status == "contradictory"
            else 25.0
            if item.match_status == "manual_review"
            else 100.0
        )
        if item.rule_score is not None and item.llm_score is not None:
            status_consistency = min(
                status_consistency,
                _clamp(100 - abs(item.rule_score - item.llm_score)),
            )
        consistency_values.append(status_consistency)
    consistency = sum(consistency_values) / len(consistency_values)

    achievement_criteria = [
        item for item in criteria if item.requirement.requirement_type == "achievement"
    ]
    impact_clarity = (
        sum(item.llm_score or 0.0 for item in achievement_criteria)
        / len(achievement_criteria)
        if achievement_criteria
        else 100.0
    )
    information_completeness = sum(
        _clamp(100 - len(item.missing_information) * 12.5) for item in criteria
    ) / len(criteria)
    factors = {
        "evidence_coverage": _clamp(evidence_coverage),
        "evidence_quality": _clamp(evidence_quality),
        "date_clarity": _clamp(date_clarity),
        "consistency": _clamp(consistency),
        "impact_clarity": _clamp(impact_clarity),
        "information_completeness": _clamp(information_completeness),
    }
    weights = {
        "evidence_coverage": 0.35,
        "evidence_quality": 0.25,
        "date_clarity": 0.15,
        "consistency": 0.15,
        "impact_clarity": 0.05,
        "information_completeness": 0.05,
    }
    confidence = sum(factors[name] * weight for name, weight in weights.items())
    return _clamp(confidence), {
        "formula_version": "screening-confidence-v3",
        "factors": factors,
        "weights": weights,
        "unknown_information_count": sum(
            len(item.missing_information) for item in criteria
        ),
        "evidence_supported_requirements": sum(
            bool(item.evidence) for item in criteria
        ),
        "total_requirements": len(criteria),
    }


def _category_scores(
    criteria: tuple[CriterionComputation, ...],
) -> dict[str, float]:
    scores: dict[str, float] = {}
    maximums: dict[str, float] = {}
    for item in criteria:
        if item.score_dimension == "eligibility_only" or (
            item.requirement.requirement_type == "skill"
            and item.match_status == "not_found"
        ):
            continue
        scores[item.score_dimension] = (
            scores.get(item.score_dimension, 0.0) + item.score
        )
        maximums[item.score_dimension] = (
            maximums.get(item.score_dimension, 0.0) + item.maximum_score
        )
    return {
        dimension: round(_clamp(scores[dimension] / maximum * 100), 2)
        if maximum
        else 0.0
        for dimension, maximum in maximums.items()
    }


def compute_screening(
    criteria: tuple[CriterionComputation, ...],
    settings: Settings,
    *,
    vacancy_title: str = "",
    vacancy_description: str = "",
) -> ScreeningComputation:
    weight_plan = build_role_weight_plan(
        criteria,
        vacancy_title=vacancy_title,
        vacancy_description=vacancy_description,
    )
    criteria = apply_role_weight_plan(criteria, weight_plan)
    base_criteria = tuple(
        item for item in criteria if item.requirement.requirement_type != "skill"
    )
    base_maximum = sum(item.maximum_score for item in base_criteria)
    base_score = (
        _clamp(sum(item.score for item in base_criteria) / base_maximum * 100)
        if base_maximum
        else 0.0
    )
    skill_bonus = sum(
        item.score
        for item in criteria
        if item.requirement.requirement_type == "skill"
        and item.match_status != "not_found"
        and item.normalized_score > 0
    )
    competitiveness_score = _clamp(base_score + skill_bonus)
    (
        eligibility_status,
        must_have_met,
        must_have_total,
        critical_missing,
        unclear_requirements,
    ) = _compute_eligibility(criteria)
    confidence, confidence_details = _confidence_factors(criteria)
    strengths = tuple(
        item.requirement.name
        for item in sorted(
            (
                item
                for item in criteria
                if item.match_status == "matched" and item.normalized_score >= 75
            ),
            key=lambda item: (item.maximum_score, item.normalized_score),
            reverse=True,
        )[:10]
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
        if competitiveness_score >= settings.screening_recommendation_strong:
            recommendation = "strong_match"
        elif competitiveness_score >= settings.screening_recommendation_good:
            recommendation = "good_match"
        elif competitiveness_score >= settings.screening_recommendation_possible:
            recommendation = "possible_match"
        else:
            recommendation = "low_match"
        if eligibility_status == "not_eligible" and recommendation in {
            "strong_match",
            "good_match",
        }:
            recommendation = "possible_match"
    return ScreeningComputation(
        criteria=criteria,
        final_score=competitiveness_score,
        competitiveness_score=competitiveness_score,
        eligibility_status=eligibility_status,
        must_have_met=must_have_met,
        must_have_total=must_have_total,
        critical_missing=critical_missing,
        unclear_requirements=unclear_requirements,
        strengths=strengths,
        scoring_profile=weight_plan.profile,
        scoring_dimensions={
            "profile_version": ROLE_SCORING_PROFILE_VERSION,
            "template_weights": weight_plan.template_weights,
            "effective_weights": weight_plan.effective_dimension_weights,
            "requirement_dimensions": {
                str(key): value
                for key, value in weight_plan.requirement_dimensions.items()
            },
            "requirement_weights": {
                str(key): value
                for key, value in weight_plan.requirement_weights.items()
            },
            "skill_bonus": {
                "base_score": round(base_score, 2),
                "awarded_points": round(skill_bonus, 2),
                "matched_requirement_ids": [
                    item.requirement.id
                    for item in criteria
                    if item.requirement.requirement_type == "skill"
                    and item.match_status != "not_found"
                    and item.normalized_score > 0
                ],
            },
        },
        category_scores=_category_scores(criteria),
        confidence_score=_clamp(confidence),
        confidence_details=confidence_details,
        confidence_level=confidence_level,
        recommendation=recommendation,
        requires_manual_review=requires_manual_review,
    )


def build_recruiter_summary(
    result: ScreeningComputation,
    _decision: FinalDecisionOutput | None,
) -> dict[str, object]:
    strong_matches = [
        {
            "requirement_id": item.requirement.id,
            "requirement": item.requirement.name,
        }
        for item in sorted(
            (
                item
                for item in result.criteria
                if item.match_status == "matched" and item.normalized_score >= 75
            ),
            key=lambda item: (item.maximum_score, item.normalized_score),
            reverse=True,
        )[:10]
    ]
    gaps = [
        {
            "requirement_id": item.requirement.id,
            "requirement": item.requirement.name,
            "status": item.match_status,
        }
        for item in result.criteria
        if (
            item.requirement.requirement_type != "skill"
            and (item.match_status != "matched" or item.normalized_score < 75)
        )
    ][:10]
    unknowns = list(
        dict.fromkeys(
            information
            for item in result.criteria
            if not (
                item.requirement.requirement_type == "skill"
                and item.match_status == "not_found"
            )
            for information in item.missing_information
        )
    )[:15]
    questions: list[str] = []
    for item in result.criteria:
        if (
            item.requirement.requirement_type == "skill"
            and item.match_status == "not_found"
        ):
            continue
        for information in item.missing_information[:2]:
            questions.append(
                f"Can you clarify {information} for {item.requirement.name}?"
            )
        if item.match_status in {"not_found", "manual_review", "contradictory"}:
            questions.append(
                f"Can you provide concrete evidence of {item.requirement.name}?"
            )
    questions = list(dict.fromkeys(questions))[:10]
    strong_names = ", ".join(str(item["requirement"]) for item in strong_matches[:3])
    gap_names = ", ".join(str(item["requirement"]) for item in gaps[:3])
    explanation_parts = [
        (
            f"The evidence-based assessment produced a {result.recommendation} "
            f"recommendation with {result.eligibility_status} minimum eligibility."
        )
    ]
    if strong_names:
        explanation_parts.append(f"Strong evidence was found for {strong_names}.")
    if gap_names:
        explanation_parts.append(f"HR should review {gap_names}.")
    explanation = " ".join(explanation_parts)
    return {
        "schema_version": "recruiter-summary-v1",
        "candidate_summary": {
            "final_score": round(result.final_score, 2),
            "competitiveness_score": round(result.competitiveness_score, 2),
            "eligibility": result.eligibility_status,
            "recommendation": result.recommendation,
            "confidence": round(result.confidence_score, 2),
        },
        "category_scores": result.category_scores,
        "strong_matches": strong_matches,
        "gaps": gaps,
        "unknowns": unknowns,
        "interview_questions": questions,
        "decision_explanation": explanation,
    }


def apply_main_agent_decision(
    result: ScreeningComputation,
    decision: FinalDecisionOutput | None,
    settings: Settings,
) -> ScreeningComputation:
    if decision is None:
        return result
    confidence = min(result.confidence_score, decision.confidence)
    manual_review = (
        result.requires_manual_review
        or decision.requires_manual_review
        or decision.recommendation == "manual_review"
        or confidence < settings.screening_confidence_low
    )
    if manual_review:
        return replace(
            result,
            confidence_score=_clamp(confidence),
            confidence_level="manual_review_required",
            recommendation="manual_review",
            requires_manual_review=True,
        )

    recommendation_rank = {
        "low_match": 0,
        "possible_match": 1,
        "good_match": 2,
        "strong_match": 3,
    }
    deterministic_rank = recommendation_rank[result.recommendation]
    agent_rank = recommendation_rank[decision.recommendation]
    recommendation = min(
        (result.recommendation, decision.recommendation),
        key=lambda item: recommendation_rank[item],
    )
    assert recommendation_rank[recommendation] == min(
        deterministic_rank,
        agent_rank,
    )
    if confidence >= settings.screening_confidence_high:
        confidence_level = "high"
    elif confidence >= settings.screening_confidence_medium:
        confidence_level = "medium"
    else:
        confidence_level = "low"
    return replace(
        result,
        confidence_score=_clamp(confidence),
        confidence_level=confidence_level,
        recommendation=recommendation,
    )


def as_decimal(value: float) -> Decimal:
    return Decimal(str(round(value, 2)))
