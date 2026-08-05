import hashlib
import hmac
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from pydantic import JsonValue
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.settings import Settings
from app.models.feedback import ScreeningFeedback
from app.models.review import ScreeningDecision
from app.models.screening import (
    ScreeningCriterionResult,
    ScreeningEvidence,
    ScreeningRun,
)
from app.modules.candidates.service import record_audit
from app.modules.feedback.schemas import (
    EvaluationExportCriterion,
    EvaluationExportFeedback,
    EvaluationExportItem,
    EvaluationExportResponse,
    FeedbackCreateRequest,
    FeedbackListResponse,
    FeedbackResponse,
    FeedbackType,
)
from app.modules.reviews.service import (
    ensure_run_is_reviewable,
    get_review_board,
    load_owned_run,
    require_active_actor,
)
from app.modules.screening.schemas import MatchStatus
from app.modules.screening.service import (
    ScreeningNotFoundError,
    ScreeningStateError,
    get_vacancy_ranking,
)

EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_PATTERN = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
SENSITIVE_FIELD_PARTS = {
    "address",
    "age",
    "birth",
    "disability",
    "display_name",
    "email",
    "ethnicity",
    "file_name",
    "gender",
    "health",
    "location",
    "marital",
    "name",
    "phone",
    "photo",
    "quoted_text",
    "religion",
    "source_text",
}
EXTRACTION_FIELDS = {
    "education_level",
    "experience",
    "experience_date_range",
    "skill",
    "total_experience_months",
}
SCORE_FIELDS = {
    "confidence_score",
    "llm_score",
    "normalized_score",
    "rule_score",
    "score",
    "semantic_score",
}
EVIDENCE_FIELDS = {
    "end_page",
    "evidence_strength",
    "llm_selected",
    "quoted_text",
    "reranker_score",
    "retrieval_score",
    "section",
    "source_page",
}


class FeedbackValidationError(ValueError):
    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message


class EvaluationExportConfigurationError(RuntimeError):
    pass


def feedback_response(feedback: ScreeningFeedback) -> FeedbackResponse:
    return FeedbackResponse(
        id=feedback.id,
        run_id=feedback.screening_run_id,
        criterion_result_id=feedback.criterion_result_id,
        evidence_id=feedback.screening_evidence_id,
        actor_user_id=feedback.actor_user_id,
        feedback_type=cast(FeedbackType, feedback.feedback_type),
        field_name=feedback.field_name,
        original_value=cast(JsonValue, feedback.original_value_json),
        corrected_value=cast(JsonValue, feedback.corrected_value_json),
        comment=feedback.comment,
        redacted_at=feedback.redacted_at,
        created_at=feedback.created_at,
    )


def _json_compatible(value: object) -> JsonValue:
    if isinstance(value, Decimal):
        return float(value)
    return cast(JsonValue, value)


def _validated_original_value(
    payload: FeedbackCreateRequest,
    criterion: ScreeningCriterionResult | None,
    evidence: ScreeningEvidence | None,
    ranking_original: int | None,
) -> JsonValue:
    field_name = payload.field_name.strip()
    original: JsonValue = payload.original_value
    if payload.feedback_type == "extraction_correction":
        if field_name not in EXTRACTION_FIELDS:
            raise FeedbackValidationError(
                "feedback_extraction_field_invalid",
                "The extraction field is not eligible for correction",
            )
    elif payload.feedback_type == "match_correction":
        if criterion is None or field_name != "match_status":
            raise FeedbackValidationError(
                "feedback_match_field_invalid",
                "Match corrections must target match_status",
            )
        original = criterion.match_status
    elif payload.feedback_type == "score_correction":
        if criterion is None or field_name not in SCORE_FIELDS:
            raise FeedbackValidationError(
                "feedback_score_field_invalid",
                "The score field is not eligible for correction",
            )
        original = _json_compatible(getattr(criterion, field_name))
    elif payload.feedback_type == "evidence_correction":
        if evidence is None:
            if field_name != "missing_evidence" or payload.original_value is not None:
                raise FeedbackValidationError(
                    "feedback_evidence_field_invalid",
                    "Missing-evidence feedback must use a null original value",
                )
        elif field_name not in EVIDENCE_FIELDS:
            raise FeedbackValidationError(
                "feedback_evidence_field_invalid",
                "The evidence field is not eligible for correction",
            )
        else:
            original = _json_compatible(getattr(evidence, field_name))
    elif payload.feedback_type == "ranking_correction":
        if field_name != "rank":
            raise FeedbackValidationError(
                "feedback_ranking_field_invalid",
                "Ranking corrections must target rank",
            )
        if ranking_original is None:
            raise FeedbackValidationError(
                "feedback_run_not_ranked",
                "The screening run is not in the current compatible ranking",
            )
        original = ranking_original

    if original != payload.original_value:
        raise FeedbackValidationError(
            "feedback_original_stale",
            "The original value no longer matches the selected screening snapshot",
        )
    return original


async def create_feedback(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    run_id: int,
    actor_user_id: int,
    payload: FeedbackCreateRequest,
) -> FeedbackResponse:
    await require_active_actor(session, organization_id, actor_user_id)
    run = await load_owned_run(session, organization_id, run_id)
    ensure_run_is_reviewable(run)

    criterion: ScreeningCriterionResult | None = None
    if payload.criterion_result_id is not None:
        criterion = await session.scalar(
            select(ScreeningCriterionResult).where(
                ScreeningCriterionResult.id == payload.criterion_result_id,
                ScreeningCriterionResult.organization_id == organization_id,
                ScreeningCriterionResult.screening_run_id == run_id,
            )
        )
        if criterion is None:
            raise FeedbackValidationError(
                "feedback_criterion_invalid",
                "The criterion does not belong to this screening run",
            )

    evidence: ScreeningEvidence | None = None
    if payload.evidence_id is not None:
        evidence = await session.scalar(
            select(ScreeningEvidence).where(
                ScreeningEvidence.id == payload.evidence_id,
                ScreeningEvidence.organization_id == organization_id,
                ScreeningEvidence.criterion_result_id == payload.criterion_result_id,
            )
        )
        if evidence is None:
            raise FeedbackValidationError(
                "feedback_evidence_invalid",
                "The evidence does not belong to the selected criterion",
            )

    ranking_original: int | None = None
    if payload.feedback_type == "ranking_correction":
        try:
            ranking = await get_vacancy_ranking(
                session,
                settings,
                organization_id,
                run.vacancy_id,
            )
        except (ScreeningNotFoundError, ScreeningStateError) as exc:
            raise FeedbackValidationError(
                "feedback_ranking_unavailable",
                "The current compatible ranking is unavailable",
            ) from exc
        ranking_original = next(
            (item.rank for item in ranking.items if item.run_id == run.id),
            None,
        )

    original_value = _validated_original_value(
        payload,
        criterion,
        evidence,
        ranking_original,
    )
    feedback = ScreeningFeedback(
        organization_id=organization_id,
        screening_run_id=run_id,
        criterion_result_id=criterion.id if criterion else None,
        screening_evidence_id=payload.evidence_id,
        actor_user_id=actor_user_id,
        feedback_type=payload.feedback_type,
        field_name=payload.field_name.strip(),
        original_value_json=original_value,
        corrected_value_json=payload.corrected_value,
        comment=payload.comment.strip(),
    )
    session.add(feedback)
    await session.flush()
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "screening_feedback.created",
        "screening_feedback",
        feedback.id,
        {
            "screening_run_id": run_id,
            "criterion_result_id": feedback.criterion_result_id,
            "screening_evidence_id": feedback.screening_evidence_id,
            "feedback_type": feedback.feedback_type,
            "field_name": feedback.field_name,
        },
    )
    await session.commit()
    return feedback_response(feedback)


async def list_feedback(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    *,
    limit: int,
    offset: int,
) -> FeedbackListResponse:
    await load_owned_run(session, organization_id, run_id)
    filters = (
        ScreeningFeedback.organization_id == organization_id,
        ScreeningFeedback.screening_run_id == run_id,
    )
    total = int(
        await session.scalar(select(func.count(ScreeningFeedback.id)).where(*filters))
        or 0
    )
    feedback = list(
        await session.scalars(
            select(ScreeningFeedback)
            .where(*filters)
            .order_by(
                ScreeningFeedback.created_at.desc(),
                ScreeningFeedback.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
    )
    return FeedbackListResponse(
        run_id=run_id,
        items=[feedback_response(item) for item in feedback],
        total=total,
        limit=limit,
        offset=offset,
    )


async def redact_document_feedback(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
    *,
    now: datetime | None = None,
) -> None:
    redacted_at = now or datetime.now(UTC)
    run_ids = select(ScreeningRun.id).where(
        ScreeningRun.organization_id == organization_id,
        ScreeningRun.candidate_document_id == document_id,
    )
    await session.execute(
        update(ScreeningFeedback)
        .where(
            ScreeningFeedback.organization_id == organization_id,
            ScreeningFeedback.screening_run_id.in_(run_ids),
        )
        .values(
            original_value_json="[redacted]",
            corrected_value_json="[redacted]",
            comment="Redacted because the source document was deleted",
            redacted_at=redacted_at,
        )
    )
    await session.execute(
        update(ScreeningDecision)
        .where(
            ScreeningDecision.organization_id == organization_id,
            ScreeningDecision.screening_run_id.in_(run_ids),
        )
        .values(
            rationale="Redacted because the source document was deleted",
            redacted_at=redacted_at,
        )
    )


def _pseudonym(
    key: str,
    entity: str,
    organization_id: int,
    entity_id: int,
) -> str:
    digest = hmac.new(
        key.encode("utf-8"),
        f"{entity}:{organization_id}:{entity_id}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{entity}-{digest[:20]}"


def _sanitize_export_value(
    value: object,
    *,
    field_name: str | None = None,
    sensitive_terms: tuple[str, ...] = (),
) -> JsonValue:
    normalized_field = (field_name or "").strip().lower()
    if any(part in normalized_field for part in SENSITIVE_FIELD_PARTS):
        return "[redacted]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        redacted = EMAIL_PATTERN.sub("[redacted-email]", value)
        redacted = PHONE_PATTERN.sub("[redacted-phone]", redacted)
        for term in sensitive_terms:
            if len(term.strip()) >= 2:
                redacted = re.sub(
                    re.escape(term.strip()),
                    "[redacted-name]",
                    redacted,
                    flags=re.IGNORECASE,
                )
        return redacted[:500]
    if isinstance(value, list):
        return [
            _sanitize_export_value(
                item,
                sensitive_terms=sensitive_terms,
            )
            for item in value[:50]
        ]
    if isinstance(value, dict):
        return {
            str(key)[:120]: _sanitize_export_value(
                item,
                field_name=str(key),
                sensitive_terms=sensitive_terms,
            )
            for key, item in list(value.items())[:50]
        }
    return cast(JsonValue, str(value)[:500])


async def export_evaluation(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int,
    *,
    limit: int,
    offset: int,
) -> EvaluationExportResponse:
    await require_active_actor(session, organization_id, actor_user_id)
    if not settings.evaluation_export_hmac_key:
        raise EvaluationExportConfigurationError(
            "Evaluation export pseudonymization is not configured"
        )
    board = await get_review_board(
        session,
        settings,
        organization_id,
        vacancy_id,
        limit=limit,
        offset=offset,
    )
    run_ids = [item.run_id for item in board.items]
    runs = (
        list(
            await session.scalars(
                select(ScreeningRun)
                .where(
                    ScreeningRun.organization_id == organization_id,
                    ScreeningRun.id.in_(run_ids),
                )
                .options(
                    selectinload(ScreeningRun.criterion_results).selectinload(
                        ScreeningCriterionResult.evidence
                    )
                )
            )
        )
        if run_ids
        else []
    )
    run_by_id = {run.id: run for run in runs}
    feedback = (
        list(
            await session.scalars(
                select(ScreeningFeedback)
                .where(
                    ScreeningFeedback.organization_id == organization_id,
                    ScreeningFeedback.screening_run_id.in_(run_ids),
                )
                .order_by(ScreeningFeedback.id)
            )
        )
        if run_ids
        else []
    )
    feedback_by_run: dict[int, list[ScreeningFeedback]] = {}
    for item in feedback:
        feedback_by_run.setdefault(item.screening_run_id, []).append(item)

    key = settings.evaluation_export_hmac_key
    items: list[EvaluationExportItem] = []
    for board_item in board.items:
        run = run_by_id.get(board_item.run_id)
        if run is None:
            continue
        criteria = [
            EvaluationExportCriterion(
                requirement_ref=_pseudonym(
                    key,
                    "requirement",
                    organization_id,
                    criterion.vacancy_requirement_id,
                ),
                requirement_type=criterion.requirement_type,
                is_required=criterion.is_required,
                weight=criterion.weight,
                score_dimension=criterion.score_dimension,
                configured_weight=criterion.configured_weight,
                ai_match_status=cast(MatchStatus, criterion.match_status),
                ai_normalized_score=criterion.normalized_score,
                ai_confidence_score=criterion.confidence_score,
                evidence_count=len(criterion.evidence),
                evidence_strengths=[
                    evidence.evidence_strength for evidence in criterion.evidence
                ],
            )
            for criterion in run.criterion_results
        ]
        corrections = [
            EvaluationExportFeedback(
                feedback_type=cast(FeedbackType, item.feedback_type),
                field_name=item.field_name,
                corrected_value=_sanitize_export_value(
                    item.corrected_value_json,
                    field_name=item.field_name,
                    sensitive_terms=(board_item.candidate_name,),
                ),
            )
            for item in feedback_by_run.get(run.id, [])
        ]
        items.append(
            EvaluationExportItem(
                run_ref=_pseudonym(key, "run", organization_id, run.id),
                candidate_ref=_pseudonym(
                    key,
                    "candidate",
                    organization_id,
                    run.candidate_id,
                ),
                final_score=board_item.final_score,
                competitiveness_score=board_item.competitiveness_score,
                eligibility_status=board_item.eligibility_status,
                must_have_met=board_item.must_have_met,
                must_have_total=board_item.must_have_total,
                critical_missing=board_item.critical_missing,
                unclear_requirements=board_item.unclear_requirements,
                strengths=board_item.strengths,
                confidence_score=board_item.confidence_score,
                confidence_details=cast(
                    dict[str, JsonValue],
                    run.confidence_details_json or {},
                ),
                confidence_level=board_item.confidence_level,
                ai_recommendation=board_item.ai_recommendation,
                hr_decision=board_item.hr_decision,
                scoring_version=run.scoring_version,
                scoring_profile=run.scoring_profile,
                scoring_dimensions=cast(
                    dict[str, JsonValue],
                    run.scoring_dimensions_json or {},
                ),
                retrieval_version=run.retrieval_version,
                prompt_version=run.prompt_version,
                evaluator_provider=run.evaluator_provider,
                evaluator_model=run.evaluator_model,
                critic_version=run.critic_version,
                evidence_critic=cast(
                    dict[str, JsonValue],
                    run.evidence_critic_json or {},
                ),
                recruiter_summary=cast(
                    dict[str, JsonValue],
                    run.recruiter_summary_json or {},
                ),
                criteria=criteria,
                feedback=corrections,
            )
        )

    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "evaluation_export.created",
        "vacancy",
        vacancy_id,
        {
            "schema_version": "screening-evaluation-export-v1",
            "exported_count": len(items),
            "total": board.total,
            "limit": limit,
            "offset": offset,
        },
    )
    await session.commit()
    return EvaluationExportResponse(
        schema_version="screening-evaluation-export-v1",
        vacancy_ref=_pseudonym(key, "vacancy", organization_id, vacancy_id),
        generated_at=datetime.now(UTC),
        items=items,
        total=board.total,
        limit=limit,
        offset=offset,
    )
