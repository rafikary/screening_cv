import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased, selectinload

from app.core.settings import Settings
from app.models.candidate import Candidate, CandidateDocument
from app.models.indexing import DocumentChunk, DocumentIndex
from app.models.parsing import CandidateProfile
from app.models.screening import (
    ScreeningCriterionResult,
    ScreeningEvidence,
    ScreeningRun,
)
from app.models.vacancy import Vacancy, VacancyRequirementVersion
from app.modules.candidates.service import record_audit
from app.modules.embeddings.providers import EmbeddingProcessingError
from app.modules.indexing.vector_store import VectorStore, VectorStoreProcessingError
from app.modules.retrieval.schemas import CriterionEvidence, EvidenceRetrievalRequest
from app.modules.retrieval.service import (
    RetrievalNotFoundError,
    RetrievalProcessingError,
    RetrievalSelectionError,
    RetrievalSnapshot,
    RetrievalStateError,
    retrieve_candidate_evidence,
)
from app.modules.screening.engine import (
    apply_main_agent_decision,
    as_decimal,
    build_recruiter_summary,
    compute_criterion,
    compute_screening,
)
from app.modules.screening.providers import (
    EvaluationEvidence,
    EvaluationRequest,
    EvaluatorMatchStatus,
    EvaluatorProcessingError,
    EvidenceCriticCriterionInput,
    EvidenceCriticIssue,
    EvidenceCriticOutput,
    EvidenceCriticRequest,
    EvidenceStrength,
    FinalCriterionInput,
    FinalDecisionRequest,
    LLMEvaluationOutput,
    ScreeningEvaluator,
)
from app.modules.screening.queue import (
    claim_next_run,
    fail_run,
    get_active_run,
    recover_expired_runs,
    update_run_progress,
)
from app.modules.screening.schemas import (
    CandidateScreeningHistoryResponse,
    CandidateSmartMatchItem,
    CandidateSmartMatchResponse,
    ConfidenceLevel,
    EligibilityStatus,
    MatchStatus,
    Recommendation,
    RecruiterSummaryResponse,
    ScreeningBatchResponse,
    ScreeningCandidateInput,
    ScreeningCreateRequest,
    ScreeningCriterionResponse,
    ScreeningEnqueueItem,
    ScreeningEvidenceListResponse,
    ScreeningEvidenceResponse,
    ScreeningRankingItem,
    ScreeningRankingResponse,
    ScreeningRunResponse,
    ScreeningRunSummary,
    ScreeningStatus,
    SmartMatchStatus,
)
from app.modules.vacancies.schemas import contains_prohibited_culture_fit

logger = logging.getLogger("cv_screening.screening")


@dataclass(frozen=True, slots=True)
class EvaluationBatchResult:
    evaluations: dict[int, LLMEvaluationOutput]
    critic_details: dict[str, object]


def _evidence_strength_label(value: int) -> EvidenceStrength:
    return cast(EvidenceStrength, {1: "weak", 2: "moderate", 3: "strong"}[value])


class ScreeningNotFoundError(LookupError):
    pass


class ScreeningStateError(RuntimeError):
    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message


def _active_requirement_version(vacancy: Vacancy) -> VacancyRequirementVersion:
    version = next(
        (
            item
            for item in vacancy.requirement_versions
            if item.version_number == vacancy.active_requirement_version
            and item.status == "published"
        ),
        None,
    )
    if vacancy.status != "published" or version is None:
        raise ScreeningStateError(
            "vacancy_requirements_not_published",
            "The vacancy does not have an active published requirement version",
        )
    if not version.requirements:
        raise ScreeningStateError(
            "vacancy_requirements_empty",
            "The active vacancy requirement version has no criteria",
        )
    _ensure_observable_requirements(version)
    return version


def _ensure_observable_requirements(version: VacancyRequirementVersion) -> None:
    prohibited = [
        requirement.name
        for requirement in version.requirements
        if contains_prohibited_culture_fit(
            requirement.name,
            requirement.canonical_name,
            requirement.description,
            requirement.evidence,
        )
    ]
    if prohibited:
        raise ScreeningStateError(
            "prohibited_culture_fit_requirement",
            "The vacancy contains a culture-fit requirement and must be revised "
            "into explicit observable behavior before screening",
        )


async def _load_vacancy(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
) -> Vacancy:
    vacancy = await session.scalar(
        select(Vacancy)
        .where(Vacancy.id == vacancy_id, Vacancy.organization_id == organization_id)
        .options(
            selectinload(Vacancy.requirement_versions).selectinload(
                VacancyRequirementVersion.requirements
            )
        )
    )
    if vacancy is None:
        raise ScreeningNotFoundError("Vacancy not found")
    return vacancy


async def _load_candidate_snapshot(
    session: AsyncSession,
    organization_id: int,
    item: ScreeningCandidateInput,
) -> tuple[Candidate, CandidateDocument, DocumentIndex, CandidateProfile]:
    candidate = await session.scalar(
        select(Candidate)
        .where(
            Candidate.id == item.candidate_id,
            Candidate.organization_id == organization_id,
            Candidate.deleted_at.is_(None),
            Candidate.status == "active",
        )
        .with_for_update()
    )
    if candidate is None:
        raise ScreeningNotFoundError(f"Candidate {item.candidate_id} not found")
    document = await session.scalar(
        select(CandidateDocument).where(
            CandidateDocument.id == item.document_id,
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.candidate_id == candidate.id,
            CandidateDocument.deleted_at.is_(None),
        )
    )
    if document is None:
        raise ScreeningNotFoundError(f"Candidate document {item.document_id} not found")
    if document.processing_status != "ready":
        raise ScreeningStateError(
            "candidate_document_not_ready",
            f"Candidate document {item.document_id} is not ready for screening",
        )
    document_index = await session.scalar(
        select(DocumentIndex).where(
            DocumentIndex.organization_id == organization_id,
            DocumentIndex.candidate_id == candidate.id,
            DocumentIndex.document_id == document.id,
            DocumentIndex.generation == document.processing_generation,
            DocumentIndex.status == "active",
        )
    )
    if (
        document_index is None
        or document_index.embedding_dimension is None
        or document_index.expected_chunk_count <= 0
        or document_index.indexed_chunk_count != document_index.expected_chunk_count
    ):
        raise ScreeningStateError(
            "candidate_document_index_incomplete",
            f"Candidate document {item.document_id} does not have a complete active index",
        )
    profile = await session.scalar(
        select(CandidateProfile).where(
            CandidateProfile.id == document_index.candidate_profile_id,
            CandidateProfile.organization_id == organization_id,
            CandidateProfile.candidate_id == candidate.id,
            CandidateProfile.source_document_id == document.id,
            CandidateProfile.generation == document_index.generation,
        )
    )
    if profile is None:
        raise ScreeningStateError(
            "candidate_profile_not_available",
            f"Candidate document {item.document_id} does not have a matching profile snapshot",
        )
    return candidate, document, document_index, profile


def _new_run(
    settings: Settings,
    vacancy: Vacancy,
    version: VacancyRequirementVersion,
    document: CandidateDocument,
    index: DocumentIndex,
    profile: CandidateProfile,
    actor_user_id: int | None,
    evidence_top_k: int,
    *,
    retry_of_run_id: int | None = None,
    now: datetime | None = None,
) -> ScreeningRun:
    return ScreeningRun(
        organization_id=vacancy.organization_id,
        vacancy_id=vacancy.id,
        candidate_id=document.candidate_id,
        candidate_document_id=document.id,
        requirement_version_id=version.id,
        candidate_profile_id=profile.id,
        document_index_id=index.id,
        retry_of_run_id=retry_of_run_id,
        document_generation=index.generation,
        index_version=index.index_version,
        requirement_version_number=version.version_number,
        evidence_top_k=evidence_top_k,
        status="queued",
        progress=0,
        attempt_count=0,
        max_attempts=settings.screening_job_max_attempts,
        available_at=now or datetime.now(UTC),
        scoring_version=settings.screening_scoring_version,
        rule_version=settings.screening_rule_version,
        semantic_version=settings.screening_semantic_version,
        confidence_version=settings.screening_confidence_version,
        retrieval_version=settings.retrieval_version,
        query_version=settings.retrieval_query_version,
        reranker_version=settings.retrieval_reranker_version,
        prompt_version=settings.screening_prompt_version,
        embedding_provider=index.embedding_provider,
        embedding_model=index.embedding_model,
        evaluator_provider=settings.screening_evaluator_provider,
        evaluator_model=settings.screening_evaluator_model,
        orchestrator_version=settings.screening_orchestrator_version,
        critic_version=settings.screening_critic_version,
        evidence_critic_json={},
        recruiter_summary_json={},
        orchestration_details_json={},
        created_by=actor_user_id,
    )


async def enqueue_screenings(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int | None,
    payload: ScreeningCreateRequest,
) -> ScreeningBatchResponse:
    if len(payload.candidates) > settings.screening_max_candidates_per_request:
        raise ScreeningStateError(
            "screening_batch_too_large",
            f"A screening request may contain at most {settings.screening_max_candidates_per_request} candidates",
        )
    vacancy = await _load_vacancy(session, organization_id, vacancy_id)
    version = _active_requirement_version(vacancy)
    evidence_top_k = payload.evidence_top_k or settings.screening_default_evidence_top_k
    items: list[ScreeningEnqueueItem] = []
    queued_count = 0
    for candidate_input in payload.candidates:
        candidate, document, index, profile = await _load_candidate_snapshot(
            session,
            organization_id,
            candidate_input,
        )
        active = await get_active_run(
            session,
            organization_id,
            vacancy_id,
            candidate.id,
            lock=True,
        )
        if active is not None:
            items.append(
                ScreeningEnqueueItem(
                    run_id=active.id,
                    candidate_id=candidate.id,
                    document_id=active.candidate_document_id,
                    status=cast(ScreeningStatus, active.status),
                    deduplicated=True,
                )
            )
            continue
        run = _new_run(
            settings,
            vacancy,
            version,
            document,
            index,
            profile,
            actor_user_id,
            evidence_top_k,
        )
        session.add(run)
        await session.flush()
        queued_count += 1
        items.append(
            ScreeningEnqueueItem(
                run_id=run.id,
                candidate_id=candidate.id,
                document_id=document.id,
                status="queued",
                deduplicated=False,
            )
        )
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "screening_run.queued",
            "screening_run",
            run.id,
            {
                "vacancy_id": vacancy_id,
                "candidate_id": candidate.id,
                "requirement_version_id": version.id,
                "document_index_id": index.id,
            },
        )
    await session.commit()
    return ScreeningBatchResponse(
        vacancy_id=vacancy_id,
        requirement_version_id=version.id,
        requirement_version=version.version_number,
        queued_count=queued_count,
        deduplicated_count=len(items) - queued_count,
        runs=items,
    )


def _smart_match_item(
    run: ScreeningRun,
    vacancy_title: str,
) -> CandidateSmartMatchItem:
    return CandidateSmartMatchItem(
        vacancy_id=run.vacancy_id,
        vacancy_title=vacancy_title,
        run_id=run.id,
        status=cast(ScreeningStatus, run.status),
        progress=run.progress,
        final_score=run.final_score,
        competitiveness_score=run.competitiveness_score or run.final_score,
        eligibility_status=cast(EligibilityStatus | None, run.eligibility_status),
        confidence_score=run.confidence_score,
        confidence_level=cast(ConfidenceLevel | None, run.confidence_level),
        recommendation=cast(Recommendation | None, run.recommendation),
    )


def _smart_match_response(
    candidate_id: int,
    document_id: int,
    matches: list[CandidateSmartMatchItem],
) -> CandidateSmartMatchResponse:
    terminal_statuses = {"completed", "manual_review", "failed", "cancelled"}
    completed_jobs = sum(item.status in terminal_statuses for item in matches)
    if not matches:
        status: SmartMatchStatus = "no_published_vacancies"
        progress = 100
    elif completed_jobs == len(matches):
        status = (
            "completed_with_failures"
            if any(item.status in {"failed", "cancelled"} for item in matches)
            else "completed"
        )
        progress = 100
    elif any(item.status == "processing" for item in matches):
        status = "processing"
        progress = round(
            sum(
                100 if item.status in terminal_statuses else item.progress
                for item in matches
            )
            / len(matches)
        )
    else:
        status = "queued"
        progress = round(
            sum(
                100 if item.status in terminal_statuses else item.progress
                for item in matches
            )
            / len(matches)
        )

    scored = [
        item
        for item in matches
        if item.status in {"completed", "manual_review"}
        and item.competitiveness_score is not None
    ]
    scored.sort(
        key=lambda item: (
            item.competitiveness_score or Decimal(0),
            item.confidence_score or Decimal(0),
            item.vacancy_title.casefold(),
        ),
        reverse=True,
    )
    ordered = scored + sorted(
        [item for item in matches if item not in scored],
        key=lambda item: item.vacancy_title.casefold(),
    )
    return CandidateSmartMatchResponse(
        candidate_id=candidate_id,
        document_id=document_id,
        status=status,
        progress=progress,
        total_jobs=len(matches),
        completed_jobs=completed_jobs,
        best_match=scored[0] if scored else None,
        matches=ordered,
    )


async def smart_match_candidate(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    candidate_id: int,
    actor_user_id: int | None,
) -> CandidateSmartMatchResponse:
    document = await session.scalar(
        select(CandidateDocument)
        .where(
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.candidate_id == candidate_id,
            CandidateDocument.deleted_at.is_(None),
        )
        .order_by(
            CandidateDocument.document_version.desc(),
            CandidateDocument.id.desc(),
        )
        .limit(1)
    )
    if document is None:
        candidate_exists = await session.scalar(
            select(Candidate.id).where(
                Candidate.id == candidate_id,
                Candidate.organization_id == organization_id,
                Candidate.deleted_at.is_(None),
            )
        )
        if candidate_exists is None:
            raise ScreeningNotFoundError("Candidate not found")
        raise ScreeningStateError(
            "candidate_document_not_found",
            "The candidate does not have a CV to map",
        )
    if document.processing_status != "ready":
        raise ScreeningStateError(
            "candidate_document_not_ready",
            "The candidate CV must finish processing before smart mapping",
        )

    candidate_input = ScreeningCandidateInput(
        candidate_id=candidate_id,
        document_id=document.id,
    )
    candidate, document, index, profile = await _load_candidate_snapshot(
        session,
        organization_id,
        candidate_input,
    )
    vacancies = list(
        await session.scalars(
            select(Vacancy)
            .where(
                Vacancy.organization_id == organization_id,
                Vacancy.status == "published",
            )
            .options(
                selectinload(Vacancy.requirement_versions).selectinload(
                    VacancyRequirementVersion.requirements
                )
            )
            .order_by(Vacancy.title.asc(), Vacancy.id.asc())
        )
    )
    valid_vacancies = [
        (vacancy, _active_requirement_version(vacancy)) for vacancy in vacancies
    ]
    if not valid_vacancies:
        return _smart_match_response(candidate.id, document.id, [])

    current_runs = list(
        await session.scalars(
            select(ScreeningRun)
            .where(
                ScreeningRun.organization_id == organization_id,
                ScreeningRun.candidate_id == candidate.id,
                ScreeningRun.candidate_document_id == document.id,
                ScreeningRun.scoring_version == settings.screening_scoring_version,
            )
            .order_by(ScreeningRun.created_at.desc(), ScreeningRun.id.desc())
        )
    )
    existing_by_snapshot: dict[tuple[int, int], ScreeningRun] = {}
    for run in current_runs:
        existing_by_snapshot.setdefault(
            (run.vacancy_id, run.requirement_version_id),
            run,
        )

    mapped_runs: list[tuple[ScreeningRun, str]] = []
    evidence_top_k = settings.screening_default_evidence_top_k
    for vacancy, version in valid_vacancies:
        existing = existing_by_snapshot.get((vacancy.id, version.id))
        if existing is not None:
            mapped_runs.append((existing, vacancy.title))
            continue

        active = await get_active_run(
            session,
            organization_id,
            vacancy.id,
            candidate.id,
            lock=True,
        )
        if active is not None:
            mapped_runs.append((active, vacancy.title))
            continue

        run = _new_run(
            settings,
            vacancy,
            version,
            document,
            index,
            profile,
            actor_user_id,
            evidence_top_k,
        )
        session.add(run)
        await session.flush()
        mapped_runs.append((run, vacancy.title))
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "screening_run.smart_mapped",
            "screening_run",
            run.id,
            {
                "vacancy_id": vacancy.id,
                "candidate_id": candidate.id,
                "requirement_version_id": version.id,
                "document_index_id": index.id,
            },
        )

    await session.commit()
    return _smart_match_response(
        candidate.id,
        document.id,
        [_smart_match_item(run, title) for run, title in mapped_runs],
    )


def _evidence_response(item: ScreeningEvidence) -> ScreeningEvidenceResponse:
    return ScreeningEvidenceResponse(
        id=item.id,
        document_chunk_id=item.document_chunk_id,
        source_page=item.source_page,
        end_page=item.end_page,
        section=item.section,
        evidence_type=item.evidence_type,
        strength=_evidence_strength_label(item.evidence_strength),
        quoted_text=item.quoted_text,
        matched_by=list(item.matched_by_json),
        dense_score=item.dense_score,
        keyword_score=item.keyword_score,
        retrieval_score=item.retrieval_score,
        reranker_score=item.reranker_score,
        evidence_strength=item.evidence_strength,
        rank=item.rank,
        llm_selected=item.llm_selected,
        redacted_at=item.redacted_at,
    )


def _criterion_response(item: ScreeningCriterionResult) -> ScreeningCriterionResponse:
    evaluation_details = item.evaluation_details_json or {}
    specialist_analysis = evaluation_details.get("specialist", {})
    if not isinstance(specialist_analysis, dict):
        specialist_analysis = {}
    return ScreeningCriterionResponse(
        id=item.id,
        requirement_id=item.vacancy_requirement_id,
        requirement_type=item.requirement_type,
        requirement_name=item.requirement_name,
        is_required=item.is_required,
        weight=item.weight,
        match_status=cast(MatchStatus, item.match_status),
        score=item.score,
        maximum_score=item.maximum_score,
        normalized_score=item.normalized_score,
        confidence_score=item.confidence_score,
        rule_score=item.rule_score,
        semantic_score=item.semantic_score,
        llm_score=item.llm_score,
        rubric_rating=item.rubric_rating,
        score_dimension=item.score_dimension,
        configured_weight=item.configured_weight,
        reason=item.reason,
        missing_information=list(item.missing_information_json),
        evaluation_method=item.evaluation_method,
        specialist_name=cast(str | None, evaluation_details.get("specialist_name")),
        specialist_version=cast(
            str | None,
            evaluation_details.get("specialist_version"),
        ),
        specialist_analysis=cast(dict[str, object], specialist_analysis),
        evidence=[_evidence_response(evidence) for evidence in item.evidence],
    )


def recruiter_summary_response(
    run: ScreeningRun,
) -> RecruiterSummaryResponse | None:
    stored = run.recruiter_summary_json or {}
    if not stored:
        return None
    criterion_by_requirement = {
        item.vacancy_requirement_id: item for item in run.criterion_results
    }

    def hydrate(items: object) -> list[dict[str, object]]:
        if not isinstance(items, list):
            return []
        hydrated: list[dict[str, object]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            requirement_id = raw.get("requirement_id")
            criterion = (
                criterion_by_requirement.get(requirement_id)
                if isinstance(requirement_id, int)
                else None
            )
            selected = (
                next(
                    (
                        evidence
                        for evidence in criterion.evidence
                        if evidence.llm_selected and evidence.quoted_text
                    ),
                    None,
                )
                if criterion is not None
                else None
            )
            if selected is None and criterion is not None:
                selected = next(
                    (
                        evidence
                        for evidence in criterion.evidence
                        if evidence.quoted_text
                    ),
                    None,
                )
            hydrated.append(
                {
                    **raw,
                    "evidence": selected.quoted_text if selected is not None else None,
                }
            )
        return hydrated

    payload = {
        **stored,
        "strong_matches": hydrate(stored.get("strong_matches")),
        "gaps": hydrate(stored.get("gaps")),
    }
    return RecruiterSummaryResponse.model_validate(payload)


def screening_run_response(run: ScreeningRun) -> ScreeningRunResponse:
    return ScreeningRunResponse(
        id=run.id,
        vacancy_id=run.vacancy_id,
        candidate_id=run.candidate_id,
        document_id=run.candidate_document_id,
        requirement_version_id=run.requirement_version_id,
        requirement_version=run.requirement_version_number,
        document_generation=run.document_generation,
        document_index_id=run.document_index_id,
        index_version=run.index_version,
        status=cast(ScreeningStatus, run.status),
        progress=run.progress,
        attempt_count=run.attempt_count,
        max_attempts=run.max_attempts,
        failure_code=run.failure_code,
        final_score=run.final_score,
        competitiveness_score=run.competitiveness_score or run.final_score,
        eligibility_status=cast(EligibilityStatus | None, run.eligibility_status),
        must_have_met=run.must_have_met,
        must_have_total=run.must_have_total,
        critical_missing=list(run.critical_missing_json or []),
        unclear_requirements=list(run.unclear_requirements_json or []),
        strengths=list(run.strengths_json or []),
        confidence_score=run.confidence_score,
        confidence_details=run.confidence_details_json or {},
        confidence_level=cast(ConfidenceLevel | None, run.confidence_level),
        recommendation=cast(Recommendation | None, run.recommendation),
        scoring_version=run.scoring_version,
        rule_version=run.rule_version,
        semantic_version=run.semantic_version,
        confidence_version=run.confidence_version,
        retrieval_version=run.retrieval_version,
        query_version=run.query_version,
        reranker_version=run.reranker_version,
        prompt_version=run.prompt_version,
        embedding_provider=run.embedding_provider,
        embedding_model=run.embedding_model,
        evaluator_provider=run.evaluator_provider,
        evaluator_model=run.evaluator_model,
        orchestrator_version=run.orchestrator_version,
        critic_version=run.critic_version,
        evidence_critic=run.evidence_critic_json or {},
        scoring_profile=run.scoring_profile,
        scoring_dimensions=run.scoring_dimensions_json or {},
        recruiter_summary=recruiter_summary_response(run),
        orchestration_details=run.orchestration_details_json or {},
        retry_of_run_id=run.retry_of_run_id,
        source_deleted_at=run.source_deleted_at,
        available_at=run.available_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
        criteria=[_criterion_response(item) for item in run.criterion_results],
    )


async def _get_run_model(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    *,
    lock: bool = False,
) -> ScreeningRun:
    statement = (
        select(ScreeningRun)
        .where(
            ScreeningRun.id == run_id, ScreeningRun.organization_id == organization_id
        )
        .options(
            selectinload(ScreeningRun.criterion_results).selectinload(
                ScreeningCriterionResult.evidence
            )
        )
    )
    if lock:
        statement = statement.with_for_update(of=ScreeningRun)
    run = await session.scalar(statement)
    if run is None:
        raise ScreeningNotFoundError("Screening run not found")
    return run


async def get_screening_run(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
) -> ScreeningRunResponse:
    return screening_run_response(
        await _get_run_model(session, organization_id, run_id)
    )


async def get_screening_evidence(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
) -> ScreeningEvidenceListResponse:
    run = await _get_run_model(session, organization_id, run_id)
    return ScreeningEvidenceListResponse(
        run_id=run.id,
        source_deleted_at=run.source_deleted_at,
        criteria=[_criterion_response(item) for item in run.criterion_results],
    )


async def get_candidate_screening_history(
    session: AsyncSession,
    organization_id: int,
    candidate_id: int,
    *,
    limit: int,
    offset: int,
) -> CandidateScreeningHistoryResponse:
    candidate_exists = await session.scalar(
        select(Candidate.id).where(
            Candidate.id == candidate_id,
            Candidate.organization_id == organization_id,
        )
    )
    if candidate_exists is None:
        raise ScreeningNotFoundError("Candidate not found")
    filters = (
        ScreeningRun.organization_id == organization_id,
        ScreeningRun.candidate_id == candidate_id,
    )
    total = int(
        await session.scalar(select(func.count(ScreeningRun.id)).where(*filters)) or 0
    )
    runs = list(
        await session.scalars(
            select(ScreeningRun)
            .where(*filters)
            .order_by(ScreeningRun.created_at.desc(), ScreeningRun.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    return CandidateScreeningHistoryResponse(
        candidate_id=candidate_id,
        total=total,
        limit=limit,
        offset=offset,
        items=[
            ScreeningRunSummary(
                id=run.id,
                vacancy_id=run.vacancy_id,
                document_id=run.candidate_document_id,
                requirement_version_id=run.requirement_version_id,
                requirement_version=run.requirement_version_number,
                status=cast(ScreeningStatus, run.status),
                progress=run.progress,
                final_score=run.final_score,
                competitiveness_score=run.competitiveness_score or run.final_score,
                eligibility_status=cast(
                    EligibilityStatus | None,
                    run.eligibility_status,
                ),
                confidence_score=run.confidence_score,
                confidence_level=cast(ConfidenceLevel | None, run.confidence_level),
                recommendation=cast(Recommendation | None, run.recommendation),
                scoring_version=run.scoring_version,
                retry_of_run_id=run.retry_of_run_id,
                source_deleted_at=run.source_deleted_at,
                created_at=run.created_at,
                completed_at=run.completed_at,
            )
            for run in runs
        ],
    )


async def retry_screening_run(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    run_id: int,
    actor_user_id: int | None,
) -> ScreeningRunResponse:
    original = await _get_run_model(session, organization_id, run_id, lock=True)
    if original.status not in {"failed", "manual_review"}:
        raise ScreeningStateError(
            "screening_run_not_retryable",
            "Only failed or manual-review screening runs can be retried",
        )
    if original.source_deleted_at is not None:
        raise ScreeningStateError(
            "screening_source_deleted",
            "The screening source document has been deleted",
        )
    expected_versions = (
        settings.screening_scoring_version,
        settings.screening_rule_version,
        settings.screening_semantic_version,
        settings.screening_confidence_version,
        settings.retrieval_version,
        settings.retrieval_query_version,
        settings.retrieval_reranker_version,
        settings.screening_prompt_version,
        settings.screening_orchestrator_version,
    )
    run_versions = (
        original.scoring_version,
        original.rule_version,
        original.semantic_version,
        original.confidence_version,
        original.retrieval_version,
        original.query_version,
        original.reranker_version,
        original.prompt_version,
        original.orchestrator_version,
    )
    if run_versions != expected_versions:
        raise ScreeningStateError(
            "screening_version_no_longer_supported",
            "The original screening version is no longer supported; create a new screening run",
        )
    active = await get_active_run(
        session,
        organization_id,
        original.vacancy_id,
        original.candidate_id,
        lock=True,
    )
    if active is not None:
        return screening_run_response(
            await _get_run_model(session, organization_id, active.id)
        )
    vacancy = await _load_vacancy(session, organization_id, original.vacancy_id)
    version = next(
        (
            item
            for item in vacancy.requirement_versions
            if item.id == original.requirement_version_id
        ),
        None,
    )
    document = await session.scalar(
        select(CandidateDocument).where(
            CandidateDocument.id == original.candidate_document_id,
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.candidate_id == original.candidate_id,
        )
    )
    index = await session.scalar(
        select(DocumentIndex).where(
            DocumentIndex.id == original.document_index_id,
            DocumentIndex.organization_id == organization_id,
            DocumentIndex.candidate_id == original.candidate_id,
            DocumentIndex.document_id == original.candidate_document_id,
        )
    )
    profile = await session.scalar(
        select(CandidateProfile).where(
            CandidateProfile.id == original.candidate_profile_id,
            CandidateProfile.organization_id == organization_id,
            CandidateProfile.candidate_id == original.candidate_id,
            CandidateProfile.source_document_id == original.candidate_document_id,
        )
    )
    if (
        version is None
        or version.status not in {"published", "archived"}
        or document is None
        or document.deleted_at is not None
        or index is None
        or index.status not in {"active", "superseded"}
        or profile is None
    ):
        raise ScreeningStateError(
            "screening_snapshot_unavailable",
            "The original screening snapshot is no longer available",
        )
    retry = _new_run(
        settings,
        vacancy,
        version,
        document,
        index,
        profile,
        actor_user_id,
        original.evidence_top_k,
        retry_of_run_id=original.id,
    )
    session.add(retry)
    await session.flush()
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "screening_run.retried",
        "screening_run",
        retry.id,
        {"retry_of_run_id": original.id},
    )
    await session.commit()
    return screening_run_response(retry)


async def get_vacancy_ranking(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    vacancy_id: int,
) -> ScreeningRankingResponse:
    vacancy = await _load_vacancy(session, organization_id, vacancy_id)
    version = _active_requirement_version(vacancy)
    numbered = (
        select(
            ScreeningRun.id.label("run_id"),
            func.row_number()
            .over(
                partition_by=ScreeningRun.candidate_id,
                order_by=(ScreeningRun.completed_at.desc(), ScreeningRun.id.desc()),
            )
            .label("candidate_row"),
        )
        .where(
            ScreeningRun.organization_id == organization_id,
            ScreeningRun.vacancy_id == vacancy_id,
            ScreeningRun.requirement_version_id == version.id,
            ScreeningRun.scoring_version == settings.screening_scoring_version,
            ScreeningRun.status.in_(("completed", "manual_review")),
            ScreeningRun.source_deleted_at.is_(None),
            ScreeningRun.competitiveness_score.is_not(None),
            ScreeningRun.confidence_score.is_not(None),
        )
        .subquery()
    )
    run_alias = aliased(ScreeningRun)
    rows = list(
        await session.execute(
            select(run_alias, Candidate.display_name)
            .join(numbered, numbered.c.run_id == run_alias.id)
            .join(Candidate, Candidate.id == run_alias.candidate_id)
            .where(
                numbered.c.candidate_row == 1,
                Candidate.organization_id == organization_id,
                Candidate.deleted_at.is_(None),
            )
            .order_by(
                run_alias.competitiveness_score.desc(),
                run_alias.confidence_score.desc(),
                Candidate.display_name.asc(),
            )
        )
    )
    items = [
        ScreeningRankingItem(
            rank=rank,
            run_id=run.id,
            candidate_id=run.candidate_id,
            candidate_name=candidate_name,
            document_id=run.candidate_document_id,
            final_score=run.final_score or Decimal(0),
            competitiveness_score=(
                run.competitiveness_score or run.final_score or Decimal(0)
            ),
            eligibility_status=cast(
                EligibilityStatus | None,
                run.eligibility_status,
            ),
            confidence_score=run.confidence_score or Decimal(0),
            confidence_level=run.confidence_level,
            recommendation=run.recommendation,
            completed_at=run.completed_at,
        )
        for rank, (run, candidate_name) in enumerate(rows, start=1)
        if run.confidence_level is not None
        and run.recommendation is not None
        and run.completed_at is not None
    ]
    return ScreeningRankingResponse(
        vacancy_id=vacancy_id,
        requirement_version_id=version.id,
        requirement_version=version.version_number,
        scoring_version=settings.screening_scoring_version,
        items=items,
    )


async def _load_processing_snapshot(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    worker_id: str,
) -> tuple[ScreeningRun, CandidateProfile, VacancyRequirementVersion]:
    run = await session.scalar(
        select(ScreeningRun).where(
            ScreeningRun.id == run_id,
            ScreeningRun.organization_id == organization_id,
            ScreeningRun.status == "processing",
            ScreeningRun.locked_by == worker_id[:160],
            ScreeningRun.source_deleted_at.is_(None),
        )
    )
    if run is None or run.candidate_profile_id is None or run.document_index_id is None:
        raise ScreeningStateError(
            "screening_snapshot_unavailable",
            "The screening snapshot is no longer available",
        )
    profile = await session.scalar(
        select(CandidateProfile)
        .where(
            CandidateProfile.id == run.candidate_profile_id,
            CandidateProfile.organization_id == organization_id,
            CandidateProfile.candidate_id == run.candidate_id,
            CandidateProfile.source_document_id == run.candidate_document_id,
            CandidateProfile.generation == run.document_generation,
        )
        .options(
            selectinload(CandidateProfile.parsed_document),
            selectinload(CandidateProfile.skills),
            selectinload(CandidateProfile.experiences),
        )
    )
    version = await session.scalar(
        select(VacancyRequirementVersion)
        .where(
            VacancyRequirementVersion.id == run.requirement_version_id,
            VacancyRequirementVersion.organization_id == organization_id,
            VacancyRequirementVersion.vacancy_id == run.vacancy_id,
            VacancyRequirementVersion.status.in_(("published", "archived")),
        )
        .options(selectinload(VacancyRequirementVersion.requirements))
        .options(selectinload(VacancyRequirementVersion.vacancy))
    )
    if profile is None or version is None or profile.parsed_document is None:
        raise ScreeningStateError(
            "screening_snapshot_unavailable",
            "The screening snapshot is no longer available",
        )
    _ensure_observable_requirements(version)
    return run, profile, version


async def _evaluate_criteria(
    evaluator: ScreeningEvaluator,
    retrieval_criteria: list[CriterionEvidence],
    version: VacancyRequirementVersion,
    concurrency: int,
    critic_version: str = "evidence-critic-v1",
    *,
    critic_required: bool = False,
) -> EvaluationBatchResult:
    requirement_by_id = {item.id: item for item in version.requirements}
    semaphore = asyncio.Semaphore(concurrency)
    requests: dict[int, EvaluationRequest] = {}

    async def evaluate(
        item: CriterionEvidence,
        *,
        critic_feedback: tuple[str, ...] = (),
    ) -> tuple[int, LLMEvaluationOutput]:
        requirement = requirement_by_id[item.requirement_id]
        request = EvaluationRequest(
            requirement_type=requirement.requirement_type,
            requirement_name=requirement.name,
            requirement_description=requirement.description or requirement.evidence,
            minimum_value=str(requirement.minimum_value)
            if requirement.minimum_value is not None
            else None,
            unit=requirement.unit,
            requirement_id=requirement.id,
            is_required=requirement.is_required,
            critic_feedback=critic_feedback,
            evidence=tuple(
                EvaluationEvidence(
                    chunk_id=evidence.document_chunk_id,
                    page=evidence.page,
                    section=evidence.section,
                    text=evidence.text,
                    evidence_type=evidence.chunk_type,
                    strength=_evidence_strength_label(evidence.evidence_strength),
                )
                for evidence in item.evidence
            ),
        )
        requests[requirement.id] = request
        async with semaphore:
            return requirement.id, await evaluator.evaluate(request)

    evaluations = dict(
        await asyncio.gather(*(evaluate(item) for item in retrieval_criteria))
    )
    critique = getattr(evaluator, "critique", None)
    if critique is None:
        if critic_required:
            raise EvaluatorProcessingError(
                "screening_critic_not_available",
                "The mandatory evidence critic is not available",
                retryable=False,
            )
        return EvaluationBatchResult(
            evaluations=evaluations,
            critic_details={
                "version": critic_version,
                "status": "not_supported",
                "revision_count": 0,
            },
        )

    def critic_request() -> EvidenceCriticRequest:
        return EvidenceCriticRequest(
            criteria=tuple(
                EvidenceCriticCriterionInput(
                    request=requests[requirement.id],
                    result=evaluations[requirement.id],
                )
                for requirement in version.requirements
                if requirement.id in evaluations
            )
        )

    initial: EvidenceCriticOutput | None = await critique(critic_request())
    if initial is None:
        if critic_required:
            raise EvaluatorProcessingError(
                "screening_critic_validation_missing",
                "The mandatory evidence critic did not validate the assessments",
                retryable=True,
            )
        return EvaluationBatchResult(
            evaluations=evaluations,
            critic_details={
                "version": critic_version,
                "status": "not_supported",
                "revision_count": 0,
            },
        )
    if not initial.issues:
        return EvaluationBatchResult(
            evaluations=evaluations,
            critic_details={
                "version": critic_version,
                "status": "passed",
                "initial_issue_count": 0,
                "revision_count": 0,
                "unresolved_issue_count": 0,
            },
        )

    issues_by_requirement: dict[int, list[EvidenceCriticIssue]] = {}
    for issue in initial.issues:
        issues_by_requirement.setdefault(issue.requirement_id, []).append(issue)
    retrieval_by_id = {item.requirement_id: item for item in retrieval_criteria}

    def feedback_text(issue: EvidenceCriticIssue) -> str:
        cap = (
            f" Recommended maximum rating: {issue.recommended_max_rating}."
            if issue.recommended_max_rating is not None
            else ""
        )
        return f"{issue.issue_type}: {issue.reason}{cap}"

    revised = await asyncio.gather(
        *(
            evaluate(
                retrieval_by_id[requirement_id],
                critic_feedback=tuple(feedback_text(issue) for issue in issues),
            )
            for requirement_id, issues in issues_by_requirement.items()
        )
    )
    evaluations.update(dict(revised))

    for requirement_id, issues in issues_by_requirement.items():
        evaluations[requirement_id] = _apply_critic_guardrail(
            evaluations[requirement_id],
            issues,
            unresolved=False,
        )

    final: EvidenceCriticOutput | None = await critique(critic_request())
    if final is None:
        raise EvaluatorProcessingError(
            "screening_critic_final_validation_missing",
            "The evidence critic did not validate the revised assessments",
            retryable=True,
        )
    final_issues_by_requirement: dict[int, list[EvidenceCriticIssue]] = {}
    for issue in final.issues:
        final_issues_by_requirement.setdefault(issue.requirement_id, []).append(issue)
    for requirement_id, issues in final_issues_by_requirement.items():
        evaluations[requirement_id] = _apply_critic_guardrail(
            evaluations[requirement_id],
            issues,
            unresolved=True,
        )

    return EvaluationBatchResult(
        evaluations=evaluations,
        critic_details={
            "version": critic_version,
            "status": "revision_applied"
            if not final.issues
            else "manual_review_required",
            "initial_issue_count": len(initial.issues),
            "revised_requirement_ids": sorted(issues_by_requirement),
            "revision_count": len(issues_by_requirement),
            "unresolved_issue_count": len(final.issues),
            "unresolved": [
                {
                    "requirement_id": issue.requirement_id,
                    "issue_type": issue.issue_type,
                    "recommended_max_rating": issue.recommended_max_rating,
                    "evidence_chunk_ids": issue.evidence_chunk_ids,
                }
                for issue in final.issues
            ],
        },
    )


def _apply_critic_guardrail(
    result: LLMEvaluationOutput,
    issues: list[EvidenceCriticIssue],
    *,
    unresolved: bool,
) -> LLMEvaluationOutput:
    caps = [
        issue.recommended_max_rating
        for issue in issues
        if issue.recommended_max_rating is not None
    ]
    rating = min([result.rating, *caps]) if caps else result.rating
    match_status = result.match_status
    if unresolved:
        match_status = "manual_review"
    elif rating != result.rating:
        match_status = (
            "not_found"
            if rating == 0 and not result.evidence
            else "manual_review"
            if rating == 0
            else "partial"
            if rating <= 2
            else "matched"
        )
    missing_information = list(result.missing_information)
    if unresolved:
        missing_information = list(
            dict.fromkeys([*missing_information, "Evidence critic requires HR review."])
        )
    revised = result.model_copy(
        update={
            "rating": rating,
            "match_status": match_status,
            "missing_information": missing_information,
        }
    )
    details = {
        **result.specialist_details,
        "critic_guardrail": {
            "issue_types": sorted({issue.issue_type for issue in issues}),
            "rating_capped": rating != result.rating,
            "unresolved": unresolved,
        },
    }
    return revised.attach_specialist_provenance(
        name=result.specialist_name,
        version=result.specialist_version,
        details=details,
    )


async def _load_career_evidence(
    session: AsyncSession,
    settings: Settings,
    run: ScreeningRun,
) -> tuple[EvaluationEvidence, ...]:
    chunks = list(
        await session.scalars(
            select(DocumentChunk)
            .where(
                DocumentChunk.organization_id == run.organization_id,
                DocumentChunk.candidate_id == run.candidate_id,
                DocumentChunk.document_id == run.candidate_document_id,
                DocumentChunk.document_index_id == run.document_index_id,
                DocumentChunk.generation == run.document_generation,
                DocumentChunk.section == "experience",
            )
            .order_by(DocumentChunk.chunk_index.asc())
            .limit(settings.screening_career_evidence_max_chunks)
        )
    )
    remaining_chars = settings.screening_career_evidence_max_chars
    evidence: list[EvaluationEvidence] = []
    for chunk in chunks:
        if remaining_chars <= 0:
            break
        text = chunk.content[:remaining_chars].strip()
        if not text:
            continue
        evidence.append(
            EvaluationEvidence(
                chunk_id=chunk.id,
                page=chunk.page_number,
                section=chunk.section,
                text=text,
                evidence_type=chunk.chunk_type,
                strength="strong",
            )
        )
        remaining_chars -= len(text)
    return tuple(evidence)


async def _evaluate_career_advisory(
    evaluator: ScreeningEvaluator,
    evidence: tuple[EvaluationEvidence, ...],
) -> dict[str, object]:
    if not evidence:
        return _career_advisory_details(None)
    try:
        advisory = await evaluator.evaluate(
            EvaluationRequest(
                requirement_type="career_consistency",
                requirement_name="Neutral career chronology advisory",
                requirement_description=(
                    "Observe explicit career progression, changes, and gaps without "
                    "affecting candidate score or recommendation."
                ),
                minimum_value=None,
                unit=None,
                evidence=evidence,
            )
        )
    except EvaluatorProcessingError as exc:
        logger.warning(
            "career_consistency_advisory_unavailable",
            extra={
                "component": "career_consistency_advisory",
                "error_code": exc.code,
                "retryable": exc.retryable,
            },
        )
        return {
            "status": "unavailable",
            "failure_code": exc.code,
            "retryable": exc.retryable,
            "affects_score": False,
            "affects_recommendation": False,
        }
    return _career_advisory_details(advisory)


def _career_advisory_details(
    advisory: LLMEvaluationOutput | None,
) -> dict[str, object]:
    if advisory is None:
        return {
            "status": "not_available",
            "reason": "No bounded work-history evidence was available.",
            "affects_score": False,
            "affects_recommendation": False,
        }
    return {
        "status": advisory.match_status,
        "confidence": advisory.confidence,
        "reason": advisory.reason,
        "specialist_name": advisory.specialist_name,
        "specialist_version": advisory.specialist_version,
        "analysis": advisory.specialist_details,
        "affects_score": False,
        "affects_recommendation": False,
    }


async def _keep_run_lease_alive(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    organization_id: int,
    run_id: int,
    worker_id: str,
) -> None:
    interval = max(5.0, min(settings.screening_job_lease_seconds / 3, 60.0))
    while True:
        await asyncio.sleep(interval)
        async with session_factory() as heartbeat_session:
            await update_run_progress(
                heartbeat_session,
                organization_id,
                run_id,
                worker_id=worker_id,
                progress=60,
                lease_seconds=settings.screening_job_lease_seconds,
            )
            await heartbeat_session.commit()


async def _process_claimed_run(
    session_factory: async_sessionmaker[AsyncSession],
    vector_store: VectorStore,
    evaluator: ScreeningEvaluator,
    settings: Settings,
    organization_id: int,
    run_id: int,
    worker_id: str,
) -> None:
    async with session_factory() as session:
        run, profile, version = await _load_processing_snapshot(
            session,
            organization_id,
            run_id,
            worker_id,
        )
        retrieval = await retrieve_candidate_evidence(
            session,
            settings,
            vector_store,
            organization_id,
            run.vacancy_id,
            run.candidate_id,
            EvidenceRetrievalRequest(
                document_id=run.candidate_document_id,
                requirement_ids=[item.id for item in version.requirements],
                top_k=run.evidence_top_k,
            ),
            snapshot=RetrievalSnapshot(
                requirement_version_id=run.requirement_version_id,
                document_index_id=cast(int, run.document_index_id),
            ),
        )
        await update_run_progress(
            session,
            organization_id,
            run_id,
            worker_id=worker_id,
            progress=45,
            lease_seconds=settings.screening_job_lease_seconds,
        )
        await session.commit()

        career_evidence = await _load_career_evidence(session, settings, run)

        heartbeat = asyncio.create_task(
            _keep_run_lease_alive(
                session_factory,
                settings,
                organization_id,
                run_id,
                worker_id,
            )
        )
        try:
            career_advisory_details = await _evaluate_career_advisory(
                evaluator,
                career_evidence,
            )
            evaluation_batch = await _evaluate_criteria(
                evaluator,
                retrieval.criteria,
                version,
                settings.screening_llm_concurrency,
                settings.screening_critic_version,
                critic_required=True,
            )
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        evaluations = evaluation_batch.evaluations
        retrieval_by_id = {item.requirement_id: item for item in retrieval.criteria}
        computations = tuple(
            compute_criterion(
                requirement,
                retrieval_by_id[requirement.id],
                profile,
                evaluations.get(requirement.id),
                settings,
            )
            for requirement in version.requirements
        )
        result = compute_screening(
            computations,
            settings,
            vacancy_title=version.vacancy.title,
            vacancy_description=version.vacancy.description,
        )
        final_decision = await evaluator.finalize(
            FinalDecisionRequest(
                deterministic_score=result.final_score,
                deterministic_confidence=result.confidence_score,
                deterministic_recommendation=cast(
                    Recommendation,
                    result.recommendation,
                ),
                criteria=[
                    FinalCriterionInput(
                        requirement_name=item.requirement.name,
                        requirement_type=item.requirement.requirement_type,
                        is_required=item.requirement.is_required,
                        match_status=cast(EvaluatorMatchStatus, item.match_status),
                        normalized_score=item.normalized_score,
                        confidence_score=item.confidence_score,
                        reason=item.reason,
                    )
                    for item in result.criteria
                ],
            )
        )
        result = apply_main_agent_decision(result, final_decision, settings)
        recruiter_summary = build_recruiter_summary(result, final_decision)

        owned = await session.scalar(
            select(ScreeningRun)
            .where(
                ScreeningRun.id == run_id,
                ScreeningRun.organization_id == organization_id,
                ScreeningRun.status == "processing",
                ScreeningRun.locked_by == worker_id[:160],
                ScreeningRun.source_deleted_at.is_(None),
            )
            .with_for_update()
        )
        if owned is None:
            raise ScreeningStateError(
                "screening_ownership_lost",
                "The screening worker no longer owns this run",
            )
        await session.execute(
            delete(ScreeningCriterionResult).where(
                ScreeningCriterionResult.screening_run_id == run_id
            )
        )
        for computation in result.criteria:
            criterion = ScreeningCriterionResult(
                organization_id=organization_id,
                screening_run_id=run_id,
                vacancy_requirement_id=computation.requirement.id,
                requirement_type=computation.requirement.requirement_type,
                requirement_name=computation.requirement.name,
                is_required=computation.requirement.is_required,
                weight=as_decimal(computation.maximum_score),
                match_status=computation.match_status,
                score=as_decimal(computation.score),
                maximum_score=as_decimal(computation.maximum_score),
                normalized_score=as_decimal(computation.normalized_score),
                confidence_score=as_decimal(computation.confidence_score),
                rule_score=as_decimal(computation.rule_score)
                if computation.rule_score is not None
                else None,
                semantic_score=as_decimal(computation.semantic_score)
                if computation.semantic_score is not None
                else None,
                llm_score=as_decimal(computation.llm_score)
                if computation.llm_score is not None
                else None,
                rubric_rating=computation.rubric_rating,
                score_dimension=computation.score_dimension,
                configured_weight=as_decimal(computation.configured_weight),
                reason=computation.reason,
                missing_information_json=list(computation.missing_information),
                evaluation_method=computation.evaluation_method,
                evaluation_details_json=computation.evaluation_details,
            )
            session.add(criterion)
            await session.flush()
            for rank, evidence in enumerate(computation.evidence, start=1):
                session.add(
                    ScreeningEvidence(
                        organization_id=organization_id,
                        criterion_result_id=criterion.id,
                        document_chunk_id=evidence.document_chunk_id,
                        source_page=evidence.page,
                        end_page=evidence.end_page,
                        section=evidence.section,
                        evidence_type=evidence.chunk_type,
                        quoted_text=evidence.text,
                        matched_by_json=list(evidence.matched_by),
                        dense_score=Decimal(str(evidence.dense_score))
                        if evidence.dense_score is not None
                        else None,
                        keyword_score=Decimal(str(evidence.keyword_score))
                        if evidence.keyword_score is not None
                        else None,
                        retrieval_score=Decimal(str(evidence.retrieval_score)),
                        reranker_score=Decimal(str(evidence.reranker_score)),
                        evidence_strength=evidence.evidence_strength,
                        rank=rank,
                        llm_selected=evidence.document_chunk_id
                        in computation.llm_selected_ids,
                    )
                )
        completed_at = datetime.now(UTC)
        owned.status = "manual_review" if result.requires_manual_review else "completed"
        owned.progress = 100
        owned.completed_at = completed_at
        owned.locked_by = None
        owned.locked_at = None
        owned.lease_expires_at = None
        owned.failure_code = None
        owned.failure_message = None
        owned.final_score = as_decimal(result.final_score)
        owned.competitiveness_score = as_decimal(result.competitiveness_score)
        owned.eligibility_status = result.eligibility_status
        owned.must_have_met = result.must_have_met
        owned.must_have_total = result.must_have_total
        owned.critical_missing_json = list(result.critical_missing)
        owned.unclear_requirements_json = list(result.unclear_requirements)
        owned.strengths_json = list(result.strengths)
        owned.confidence_score = as_decimal(result.confidence_score)
        owned.confidence_details_json = result.confidence_details
        owned.confidence_level = result.confidence_level
        owned.recommendation = result.recommendation
        owned.orchestrator_version = settings.screening_orchestrator_version
        owned.critic_version = settings.screening_critic_version
        owned.evidence_critic_json = evaluation_batch.critic_details
        owned.scoring_profile = result.scoring_profile
        owned.scoring_dimensions_json = result.scoring_dimensions
        owned.recruiter_summary_json = recruiter_summary
        orchestration_details: dict[str, object] = (
            {
                "recommendation": final_decision.recommendation,
                "confidence": final_decision.confidence,
                "requires_manual_review": final_decision.requires_manual_review,
                "reason": final_decision.reason,
                "strengths": final_decision.strengths,
                "gaps": final_decision.gaps,
                "guarded_recommendation": result.recommendation,
            }
            if final_decision is not None
            else {"status": "deterministic_only"}
        )
        orchestration_details["career_consistency"] = career_advisory_details
        orchestration_details["evidence_critic"] = evaluation_batch.critic_details
        owned.orchestration_details_json = orchestration_details
        await record_audit(
            session,
            organization_id,
            owned.created_by,
            "screening_run.completed",
            "screening_run",
            owned.id,
            {
                "status": owned.status,
                "final_score": float(owned.final_score),
                "competitiveness_score": float(owned.competitiveness_score),
                "eligibility_status": owned.eligibility_status,
                "confidence_score": float(owned.confidence_score),
                "recommendation": owned.recommendation,
            },
        )
        await session.commit()


def _processing_failure(exc: Exception) -> tuple[str, str, bool]:
    if isinstance(exc, EvaluatorProcessingError):
        return exc.code, exc.safe_message, exc.retryable
    if isinstance(
        exc,
        (
            RetrievalProcessingError,
            EmbeddingProcessingError,
            VectorStoreProcessingError,
        ),
    ):
        return exc.code, exc.safe_message, exc.retryable
    if isinstance(exc, RetrievalStateError):
        return exc.code, exc.safe_message, False
    if isinstance(
        exc, (RetrievalNotFoundError, RetrievalSelectionError, ScreeningStateError)
    ):
        code = getattr(exc, "code", "screening_snapshot_invalid")
        message = getattr(exc, "safe_message", str(exc))
        return code, message, False
    logger.exception(
        "screening_run_unexpected_failure",
        extra={"component": "screening_worker", "error_type": type(exc).__name__},
    )
    return "screening_internal_error", "The screening run could not be completed", True


async def run_screening_cycle(
    session_factory: async_sessionmaker[AsyncSession],
    vector_store: VectorStore,
    evaluator: ScreeningEvaluator,
    settings: Settings,
    worker_id: str,
) -> bool:
    async with session_factory() as session:
        await recover_expired_runs(
            session,
            retry_base_seconds=settings.screening_job_retry_base_seconds,
        )
        run = await claim_next_run(
            session,
            worker_id,
            lease_seconds=settings.screening_job_lease_seconds,
        )
        if run is None:
            await session.commit()
            return False
        organization_id = run.organization_id
        run_id = run.id
        await session.commit()
    try:
        await _process_claimed_run(
            session_factory,
            vector_store,
            evaluator,
            settings,
            organization_id,
            run_id,
            worker_id,
        )
    except Exception as exc:  # noqa: BLE001 - every worker failure must become durable state
        code, message, retryable = _processing_failure(exc)
        async with session_factory() as session:
            try:
                failed = await fail_run(
                    session,
                    organization_id,
                    run_id,
                    worker_id=worker_id,
                    failure_code=code,
                    safe_failure_message=message,
                    retryable=retryable,
                    retry_base_seconds=settings.screening_job_retry_base_seconds,
                )
                await record_audit(
                    session,
                    organization_id,
                    failed.created_by,
                    "screening_run.retry_scheduled"
                    if failed.status == "queued"
                    else "screening_run.failed",
                    "screening_run",
                    failed.id,
                    {
                        "failure_code": failed.failure_code,
                        "attempt_count": failed.attempt_count,
                    },
                )
                await session.commit()
            except LookupError:
                await session.rollback()
                logger.warning(
                    "screening_failure_state_not_written",
                    extra={"component": "screening_worker", "run_id": run_id},
                )
    return True


async def redact_document_screening_evidence(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
    *,
    now: datetime | None = None,
) -> None:
    redacted_at = now or datetime.now(UTC)
    criterion_ids = (
        select(ScreeningCriterionResult.id)
        .join(
            ScreeningRun, ScreeningRun.id == ScreeningCriterionResult.screening_run_id
        )
        .where(
            ScreeningRun.organization_id == organization_id,
            ScreeningRun.candidate_document_id == document_id,
        )
    )
    await session.execute(
        update(ScreeningEvidence)
        .where(
            ScreeningEvidence.organization_id == organization_id,
            ScreeningEvidence.criterion_result_id.in_(criterion_ids),
        )
        .values(
            quoted_text=None,
            document_chunk_id=None,
            redacted_at=redacted_at,
        )
    )
    await session.execute(
        update(ScreeningRun)
        .where(
            ScreeningRun.organization_id == organization_id,
            ScreeningRun.candidate_document_id == document_id,
        )
        .values(source_deleted_at=redacted_at)
    )
    await session.execute(
        update(ScreeningRun)
        .where(
            ScreeningRun.organization_id == organization_id,
            ScreeningRun.candidate_document_id == document_id,
            ScreeningRun.status.in_(("queued", "processing")),
        )
        .values(
            status="cancelled",
            completed_at=redacted_at,
            locked_by=None,
            locked_at=None,
            lease_expires_at=None,
            failure_code="screening_source_deleted",
            failure_message="The screening source document was deleted",
        )
    )
