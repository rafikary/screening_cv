from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from app.core.settings import Settings
from app.models.candidate import Candidate, CandidateDocument
from app.models.indexing import DocumentIndex
from app.models.parsing import (
    CandidateExperience,
    CandidateProfile,
    CandidateSkill,
    ParsedDocument,
)
from app.models.screening import (
    ScreeningCriterionResult,
    ScreeningEvidence,
    ScreeningRun,
)
from app.models.vacancy import Vacancy, VacancyRequirement, VacancyRequirementVersion
from app.modules.retrieval.schemas import CriterionEvidence, RetrievedEvidence
from app.modules.screening import service as screening_service
from app.modules.screening.engine import compute_criterion, compute_screening
from app.modules.screening.providers import (
    EvaluationEvidence,
    EvaluationRequest,
    EvaluatorProcessingError,
    LLMEvaluationOutput,
    OpenAIScreeningEvaluator,
)
from app.modules.screening.queue import claim_next_run, fail_run, recover_expired_runs
from app.modules.screening.schemas import (
    CandidateSmartMatchItem,
    ScreeningCreateRequest,
)
from app.modules.screening.service import (
    _evaluate_criteria,
    _smart_match_response,
    get_candidate_screening_history,
    get_vacancy_ranking,
    redact_document_screening_evidence,
    smart_match_candidate,
)


def test_smart_match_selects_highest_score_with_confidence_tiebreaker() -> None:
    matches = [
        CandidateSmartMatchItem(
            vacancy_id=1,
            vacancy_title="Backend Engineer",
            run_id=10,
            status="completed",
            progress=100,
            final_score=Decimal("88.00"),
            confidence_score=Decimal("82.00"),
            confidence_level="high",
            recommendation="good_match",
        ),
        CandidateSmartMatchItem(
            vacancy_id=2,
            vacancy_title="Platform Engineer",
            run_id=11,
            status="completed",
            progress=100,
            final_score=Decimal("88.00"),
            confidence_score=Decimal("91.00"),
            confidence_level="high",
            recommendation="strong_match",
        ),
    ]

    response = _smart_match_response(5, 10, matches)

    assert response.status == "completed"
    assert response.progress == 100
    assert response.best_match is not None
    assert response.best_match.vacancy_id == 2
    assert [item.vacancy_id for item in response.matches] == [2, 1]


def test_smart_match_reports_aggregate_processing_progress() -> None:
    matches = [
        CandidateSmartMatchItem(
            vacancy_id=1,
            vacancy_title="Backend Engineer",
            run_id=10,
            status="completed",
            progress=100,
            final_score=Decimal("80.00"),
            confidence_score=Decimal("85.00"),
            confidence_level="high",
            recommendation="good_match",
        ),
        CandidateSmartMatchItem(
            vacancy_id=2,
            vacancy_title="Platform Engineer",
            run_id=11,
            status="processing",
            progress=40,
            final_score=None,
            confidence_score=None,
            confidence_level=None,
            recommendation=None,
        ),
    ]

    response = _smart_match_response(5, 10, matches)

    assert response.status == "processing"
    assert response.progress == 70
    assert response.completed_jobs == 1
    assert response.total_jobs == 2


@pytest.mark.asyncio
async def test_smart_match_reuses_current_snapshot_and_scopes_every_lookup() -> None:
    now = datetime.now(UTC)
    candidate = Candidate(
        id=5,
        organization_id=2,
        display_name="Candidate A",
        status="active",
        created_at=now,
        updated_at=now,
    )
    document = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=100,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="private",
        document_version=1,
        processing_status="ready",
        processing_generation=1,
        created_at=now,
        updated_at=now,
    )
    index = DocumentIndex(
        id=70,
        organization_id=2,
        candidate_id=5,
        document_id=10,
        parsed_document_id=30,
        candidate_profile_id=40,
        generation=1,
        index_version=1,
        status="active",
        indexing_version="index-v1",
        chunking_version="chunk-v1",
        embedding_provider="openrouter",
        embedding_model="model",
        embedding_dimension=1024,
        vector_store_provider="chroma",
        collection_name="candidate_cv_chunks_v1",
        expected_chunk_count=1,
        indexed_chunk_count=1,
        created_at=now,
        updated_at=now,
    )
    requirement = _requirement()
    version = VacancyRequirementVersion(
        id=20,
        organization_id=2,
        vacancy_id=1,
        version_number=1,
        status="published",
        source_type="manual",
        schema_version="vacancy-requirements-v1",
        created_at=now,
        updated_at=now,
    )
    version.requirements = [requirement]
    vacancy = Vacancy(
        id=1,
        organization_id=2,
        title="Backend Engineer",
        description="Build APIs",
        status="published",
        requirement_schema_version="vacancy-requirements-v1",
        active_requirement_version=1,
        created_at=now,
        updated_at=now,
    )
    vacancy.requirement_versions = [version]
    existing = _run(status="completed")
    existing.progress = 100
    existing.final_score = Decimal("88.00")
    existing.confidence_score = Decimal("90.00")
    existing.confidence_level = "high"
    existing.recommendation = "good_match"

    class Session:
        def __init__(self) -> None:
            self.scalar_results = [document, candidate, document, index, _profile()]
            self.scalars_results = [[vacancy], [existing]]
            self.statements: list[Any] = []
            self.added: list[Any] = []
            self.committed = False

        async def scalar(self, statement: Any) -> Any:
            self.statements.append(statement)
            return self.scalar_results.pop(0)

        async def scalars(self, statement: Any) -> list[Any]:
            self.statements.append(statement)
            return self.scalars_results.pop(0)

        def add(self, item: Any) -> None:
            self.added.append(item)

        async def commit(self) -> None:
            self.committed = True

    session = Session()
    response = await smart_match_candidate(
        session,  # type: ignore[arg-type]
        Settings(),
        2,
        5,
        7,
    )

    assert response.best_match is not None
    assert response.best_match.vacancy_id == 1
    assert session.added == []
    assert session.committed is True
    sql = "\n".join(
        str(statement.compile(dialect=postgresql.dialect()))
        for statement in session.statements
    )
    assert "candidate_documents.organization_id" in sql
    assert "candidates.organization_id" in sql
    assert "vacancies.organization_id" in sql
    assert "screening_runs.organization_id" in sql


def _profile(
    *, parse_quality: int = 90, extraction_quality: int = 90
) -> CandidateProfile:
    now = datetime.now(UTC)
    parsed = ParsedDocument(
        id=30,
        organization_id=2,
        document_id=10,
        generation=1,
        normalized_text="normalized",
        pages_json=[],
        sections_json=[],
        parse_metadata_json={},
        quality_signals_json={},
        parse_quality_score=Decimal(parse_quality),
        schema_version="candidate-parse-v1",
        quality_version="parse-quality-v1",
        parser_provider="llamaparse",
        parser_version="agentic:latest",
        created_at=now,
    )
    profile = CandidateProfile(
        id=40,
        organization_id=2,
        candidate_id=5,
        source_document_id=10,
        parsed_document_id=30,
        generation=1,
        summary="Backend engineer",
        total_experience_months=36,
        education_level="Bachelor of Computer Science",
        profile_schema_version="candidate-profile-v1",
        extraction_provider="openai",
        extraction_model="gpt-5.6-terra",
        extraction_prompt_version="candidate-profile-openai-v1",
        extraction_quality_score=Decimal(extraction_quality),
        manual_review_reasons_json=[],
        created_at=now,
        updated_at=now,
    )
    profile.parsed_document = parsed
    profile.skills = [
        CandidateSkill(
            id=50,
            organization_id=2,
            candidate_profile_id=40,
            name="FastAPI",
            canonical_name="FastAPI",
            evidence_level=4,
            experience_months=24,
            source_section="experience",
            source_page=2,
            source_text="Built production services with FastAPI.",
            created_at=now,
        )
    ]
    profile.experiences = [
        CandidateExperience(
            id=60,
            organization_id=2,
            candidate_profile_id=40,
            company="Example",
            position="Backend Engineer",
            start_date="2022-01",
            end_date="2025-01",
            is_current=False,
            dates_ambiguous=False,
            description="Built APIs",
            source_page=2,
            source_text="Backend Engineer at Example",
            created_at=now,
        )
    ]
    return profile


def _requirement(
    requirement_id: int = 70,
    *,
    name: str = "FastAPI",
    requirement_type: str = "skill",
    weight: int = 100,
    required: bool = True,
) -> VacancyRequirement:
    return VacancyRequirement(
        id=requirement_id,
        organization_id=2,
        version_id=20,
        requirement_type=requirement_type,
        name=name,
        canonical_name=name,
        description=f"Production use of {name}",
        is_required=required,
        weight=Decimal(weight),
        minimum_value=None,
        unit=None,
        evidence=None,
        metadata_json={},
        created_at=datetime.now(UTC),
    )


def _evidence(chunk_id: int = 80) -> RetrievedEvidence:
    return RetrievedEvidence(
        document_chunk_id=chunk_id,
        page=2,
        end_page=2,
        section="experience",
        chunk_type="work_experience",
        text="Built and operated production APIs with FastAPI.",
        matched_by=["dense", "keyword"],
        dense_score=0.92,
        keyword_score=1,
        retrieval_score=0.9,
        reranker_score=0.95,
        evidence_strength=3,
    )


def _retrieval(
    requirement: VacancyRequirement, *, found: bool = True
) -> CriterionEvidence:
    return CriterionEvidence(
        requirement_id=requirement.id,
        requirement_type=requirement.requirement_type,
        requirement_name=requirement.name,
        query="evidence query",
        status="found" if found else "not_found",
        evidence=[_evidence()] if found else [],
    )


def _llm(*, status: str = "matched") -> LLMEvaluationOutput:
    supporting = [80] if status in {"matched", "partial"} else []
    contradictory = [80] if status == "contradictory" else []
    return LLMEvaluationOutput(
        match_status=status,
        relevance_score=94,
        depth_score=90,
        confidence=92,
        reason="The cited experience demonstrates production usage.",
        supporting_chunk_ids=supporting,
        contradictory_chunk_ids=contradictory,
    )


def test_evaluator_normalizes_fractional_gateway_scores_to_percentages() -> None:
    output = LLMEvaluationOutput(
        match_status="partial",
        relevance_score=0.8,
        depth_score=0.5,
        confidence=0.9,
        reason="The experience is partially relevant.",
        supporting_chunk_ids=[80],
    )

    assert output.relevance_score == 80
    assert output.depth_score == 50
    assert output.confidence == 90


def test_screening_request_rejects_duplicate_candidate_document_pair() -> None:
    with pytest.raises(ValidationError, match="must be unique"):
        ScreeningCreateRequest(
            candidates=[
                {"candidate_id": 5, "document_id": 10},
                {"candidate_id": 5, "document_id": 10},
            ]
        )


def test_screening_settings_require_valid_weights_and_threshold_order() -> None:
    with pytest.raises(ValidationError, match="component weights must total 1"):
        Settings(screening_rule_weight=0.5)
    with pytest.raises(
        ValidationError, match="recommendation thresholds must be ordered"
    ):
        Settings(screening_recommendation_possible=80, screening_recommendation_good=70)


def test_structured_profile_can_score_without_retrieved_chunks() -> None:
    requirement = _requirement()
    criterion = compute_criterion(
        requirement,
        _retrieval(requirement, found=False),
        _profile(),
        None,
        Settings(),
    )

    assert criterion.rule_score == 100
    assert criterion.normalized_score == 100
    assert criterion.match_status == "matched"
    assert criterion.score == 100
    assert criterion.evidence == ()


@pytest.mark.asyncio
async def test_custom_requirement_evaluator_receives_fallback_evidence_context() -> (
    None
):
    requirement = _requirement(
        requirement_type="custom",
        name="Relevant experience described in vacancy",
    )
    requirement.description = None
    requirement.evidence = "Build and integrate agentic AI workflows."
    version = VacancyRequirementVersion(
        id=20,
        organization_id=2,
        vacancy_id=1,
        version_number=1,
        status="published",
        source_type="text",
        schema_version="vacancy-requirements-v1",
    )
    version.requirements = [requirement]
    requests: list[EvaluationRequest] = []

    class Evaluator:
        async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
            requests.append(request)
            return _llm()

    await _evaluate_criteria(
        Evaluator(),  # type: ignore[arg-type]
        (_retrieval(requirement),),
        version,
        concurrency=1,
    )

    assert requests[0].requirement_description == requirement.evidence


def test_screening_combines_rule_semantic_llm_and_marks_cited_evidence() -> None:
    requirement = _requirement()
    criterion = compute_criterion(
        requirement,
        _retrieval(requirement),
        _profile(),
        _llm(),
        Settings(),
    )
    result = compute_screening((criterion,), Settings())

    assert criterion.rule_score == 100
    assert criterion.semantic_score == pytest.approx(92)
    assert criterion.llm_score == pytest.approx(92.4)
    assert criterion.normalized_score == pytest.approx(95.72)
    assert criterion.llm_selected_ids == frozenset({80})
    assert result.final_score == pytest.approx(95.72)
    assert result.confidence_score != result.final_score
    assert result.recommendation == "strong_match"
    assert not result.requires_manual_review


def test_contradictory_evidence_routes_run_to_manual_review_without_erasing_score() -> (
    None
):
    requirement = _requirement()
    criterion = compute_criterion(
        requirement,
        _retrieval(requirement),
        _profile(),
        _llm(status="contradictory"),
        Settings(),
    )
    result = compute_screening((criterion,), Settings())

    assert criterion.match_status == "contradictory"
    assert criterion.normalized_score > 0
    assert criterion.confidence_score < 60
    assert result.final_score > 0
    assert result.confidence_level == "manual_review_required"
    assert result.recommendation == "manual_review"


def test_missing_required_criterion_caps_high_recommendation() -> None:
    settings = Settings(screening_confidence_low=0)
    strong_requirement = _requirement(70, weight=90, required=False)
    missing_requirement = _requirement(71, name="Kubernetes", weight=10, required=True)
    strong = compute_criterion(
        strong_requirement,
        _retrieval(strong_requirement),
        _profile(),
        _llm(),
        settings,
    )
    missing = compute_criterion(
        missing_requirement,
        _retrieval(missing_requirement, found=False),
        _profile(),
        None,
        settings,
    )
    result = compute_screening((strong, missing), settings)

    assert result.final_score > 85
    assert result.recommendation == "possible_match"


def test_evaluator_rejects_unknown_or_missing_citations() -> None:
    evidence = (
        EvaluationEvidence(chunk_id=80, page=2, section="experience", text="evidence"),
    )
    with pytest.raises(EvaluatorProcessingError) as unknown:
        OpenAIScreeningEvaluator._validate_grounding(
            _llm().model_copy(update={"supporting_chunk_ids": [999]}),
            evidence,
        )
    assert unknown.value.code == "screening_evaluator_invalid_citation"

    with pytest.raises(EvaluatorProcessingError) as missing:
        OpenAIScreeningEvaluator._validate_grounding(
            _llm().model_copy(update={"supporting_chunk_ids": []}),
            evidence,
        )
    assert missing.value.code == "screening_evaluator_missing_citation"


@pytest.mark.asyncio
async def test_openai_evaluator_uses_bounded_structured_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    closed = False

    class Responses:
        async def parse(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return SimpleNamespace(status="completed", output_parsed=_llm())

    class Client:
        responses = Responses()

        async def close(self) -> None:
            nonlocal closed
            closed = True

    from app.modules.screening import providers as provider_module

    monkeypatch.setattr(
        provider_module, "create_openai_client", lambda *_args, **_kwargs: Client()
    )
    evaluator = OpenAIScreeningEvaluator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_api_mode="responses",
            screening_evaluator_max_output_tokens=800,
        )
    )
    result = await evaluator.evaluate(
        EvaluationRequest(
            requirement_type="skill",
            requirement_name="FastAPI",
            requirement_description="Production use",
            minimum_value=None,
            unit=None,
            evidence=(
                EvaluationEvidence(
                    chunk_id=80,
                    page=2,
                    section="experience",
                    text="Built production services with FastAPI.",
                ),
            ),
        )
    )
    await evaluator.aclose()

    assert result.match_status == "matched"
    assert len(calls) == 1
    assert "chunk_id=80" in calls[0]["input"]
    assert "Built production services with FastAPI" in calls[0]["input"]
    assert calls[0]["text_format"] is LLMEvaluationOutput
    assert calls[0]["max_output_tokens"] == 800
    assert calls[0]["reasoning"] == {"effort": "low"}
    assert calls[0]["store"] is False
    assert closed


def _run(*, status: str = "queued", attempt_count: int = 0) -> ScreeningRun:
    now = datetime.now(UTC)
    return ScreeningRun(
        id=90,
        organization_id=2,
        vacancy_id=1,
        candidate_id=5,
        candidate_document_id=10,
        requirement_version_id=20,
        candidate_profile_id=40,
        document_index_id=70,
        document_generation=1,
        index_version=1,
        requirement_version_number=1,
        evidence_top_k=5,
        status=status,
        progress=0,
        attempt_count=attempt_count,
        max_attempts=3,
        available_at=now,
        scoring_version="screening-score-v1",
        rule_version="screening-rules-v1",
        semantic_version="screening-semantic-v1",
        confidence_version="screening-confidence-v1",
        retrieval_version="candidate-retrieval-v1",
        query_version="criterion-query-v1",
        reranker_version="weighted-evidence-v1",
        prompt_version="evidence-evaluator-openai-v1",
        embedding_provider="openrouter",
        embedding_model="model",
        evaluator_provider="openai",
        evaluator_model="gpt-5.6-terra",
        created_at=now,
        updated_at=now,
    )


class QueueSession:
    def __init__(
        self,
        scalar_result: ScreeningRun | None = None,
        runs: list[ScreeningRun] | None = None,
    ) -> None:
        self.scalar_result = scalar_result
        self.runs = runs or []
        self.flushes = 0

    async def scalar(self, _statement: object) -> ScreeningRun | None:
        return self.scalar_result

    async def scalars(self, _statement: object) -> list[ScreeningRun]:
        return self.runs

    async def flush(self) -> None:
        self.flushes += 1


@pytest.mark.asyncio
async def test_screening_queue_claims_and_retries_with_exponential_delay() -> None:
    now = datetime.now(UTC)
    run = _run()
    session = QueueSession(run)
    claimed = await claim_next_run(
        session,  # type: ignore[arg-type]
        "worker-1",
        lease_seconds=120,
        now=now,
    )
    assert claimed is run
    assert run.status == "processing"
    assert run.attempt_count == 1
    assert run.lease_expires_at == now + timedelta(seconds=120)

    await fail_run(
        session,  # type: ignore[arg-type]
        2,
        90,
        worker_id="worker-1",
        failure_code="temporary",
        safe_failure_message="Temporary provider failure",
        retryable=True,
        retry_base_seconds=30,
        now=now,
    )
    assert run.status == "queued"
    assert run.available_at == now + timedelta(seconds=30)
    assert run.failure_message == "Temporary provider failure"


@pytest.mark.asyncio
async def test_expired_screening_run_fails_after_attempt_limit() -> None:
    now = datetime.now(UTC)
    run = _run(status="processing", attempt_count=3)
    run.lease_expires_at = now - timedelta(seconds=1)
    session = QueueSession(runs=[run])

    count = await recover_expired_runs(
        session,  # type: ignore[arg-type]
        retry_base_seconds=30,
        now=now,
    )

    assert count == 1
    assert run.status == "failed"
    assert run.completed_at == now
    assert run.failure_code == "screening_worker_lease_expired"


@pytest.mark.asyncio
async def test_screening_claim_uses_skip_locked() -> None:
    class Session:
        statement: Any = None

        async def scalar(self, statement: Any) -> None:
            self.statement = statement

    session = Session()
    assert (
        await claim_next_run(
            session,  # type: ignore[arg-type]
            "worker-1",
            lease_seconds=120,
        )
        is None
    )
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "WHERE screening_runs.status" in sql


@pytest.mark.asyncio
async def test_candidate_screening_history_keeps_terminal_and_deleted_source_runs() -> (
    None
):
    run = _run(status="completed")
    run.final_score = Decimal("88.50")
    run.confidence_score = Decimal("82.00")
    run.confidence_level = "high"
    run.recommendation = "strong_match"
    run.completed_at = datetime.now(UTC)
    run.source_deleted_at = datetime.now(UTC)

    class Session:
        def __init__(self) -> None:
            self.scalar_results = [5, 1]

        async def scalar(self, _statement: Any) -> Any:
            return self.scalar_results.pop(0)

        async def scalars(self, _statement: Any) -> list[ScreeningRun]:
            return [run]

    history = await get_candidate_screening_history(
        Session(),  # type: ignore[arg-type]
        2,
        5,
        limit=50,
        offset=0,
    )

    assert history.total == 1
    assert history.items[0].final_score == Decimal("88.50")
    assert history.items[0].source_deleted_at is not None


@pytest.mark.asyncio
async def test_ranking_query_selects_latest_compatible_run_and_excludes_deleted_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    requirement = _requirement()
    version = VacancyRequirementVersion(
        id=20,
        organization_id=2,
        vacancy_id=1,
        version_number=1,
        status="published",
        source_type="manual",
        schema_version="vacancy-requirements-v1",
        created_at=now,
        updated_at=now,
    )
    version.requirements = [requirement]
    vacancy = Vacancy(
        id=1,
        organization_id=2,
        title="Backend Engineer",
        description="Build APIs",
        status="published",
        requirement_schema_version="vacancy-requirements-v1",
        active_requirement_version=1,
        created_at=now,
        updated_at=now,
    )
    vacancy.requirement_versions = [version]

    async def load_vacancy(*_args: Any, **_kwargs: Any) -> Vacancy:
        return vacancy

    monkeypatch.setattr(screening_service, "_load_vacancy", load_vacancy)

    class Session:
        statement: Any = None

        async def execute(self, statement: Any) -> list[Any]:
            self.statement = statement
            return []

    session = Session()
    response = await get_vacancy_ranking(
        session,  # type: ignore[arg-type]
        Settings(),
        2,
        1,
    )
    sql = str(session.statement.compile(dialect=postgresql.dialect()))

    assert response.items == []
    assert response.requirement_version_id == 20
    assert "row_number() OVER (PARTITION BY screening_runs.candidate_id" in sql
    assert "screening_runs.requirement_version_id" in sql
    assert "screening_runs.scoring_version" in sql
    assert "screening_runs.source_deleted_at IS NULL" in sql
    assert "candidates.deleted_at IS NULL" in sql


@pytest.mark.asyncio
async def test_document_redaction_scrubs_quotes_cancels_runs_and_is_scoped() -> None:
    class Session:
        def __init__(self) -> None:
            self.statements: list[Any] = []

        async def execute(self, statement: Any) -> None:
            self.statements.append(statement)

    session = Session()
    await redact_document_screening_evidence(
        session,  # type: ignore[arg-type]
        2,
        10,
        now=datetime.now(UTC),
    )
    assert len(session.statements) == 3
    sql = "\n".join(
        str(statement.compile(dialect=postgresql.dialect()))
        for statement in session.statements
    )
    assert "UPDATE screening_evidence" in sql
    assert "quoted_text" in sql
    assert "document_chunk_id" in sql
    assert sql.count("UPDATE screening_runs") == 2
    assert "screening_runs.organization_id" in sql
    assert "screening_runs.candidate_document_id" in sql


def test_screening_models_preserve_immutable_result_relationships() -> None:
    assert ScreeningRun.__table__.name == "screening_runs"
    assert ScreeningCriterionResult.__table__.name == "screening_criterion_results"
    assert ScreeningEvidence.__table__.name == "screening_evidence"
    assert ScreeningRun.__table__.c.document_index_id.foreign_keys
    assert ScreeningEvidence.__table__.c.quoted_text.nullable
    assert ScreeningEvidence.__table__.c.document_chunk_id.nullable
    active_index = next(
        index
        for index in ScreeningRun.__table__.indexes
        if index.name == "ux_screening_runs_active_candidate"
    )
    assert active_index.unique
    assert active_index.dialect_options["postgresql"]["where"] is not None
