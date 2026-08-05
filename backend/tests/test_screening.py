import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from agno.models.openai import OpenAIChat
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from app.core.settings import Settings
from app.models.candidate import Candidate, CandidateDocument
from app.models.indexing import DocumentChunk, DocumentIndex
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
from app.modules.screening.agents import AgnoScreeningOrchestrator
from app.modules.screening.agents.schemas import (
    AchievementEvidence,
    AchievementSpecialistOutput,
    CareerConsistencySpecialistOutput,
    CareerObservation,
    DomainConceptEvidence,
    DomainSpecialistOutput,
    EducationSpecialistOutput,
    ExperienceDimensions,
    ExperienceRequirementAnalysis,
    ExperienceSpecialistOutput,
    SkillSpecialistOutput,
)
from app.modules.screening.engine import (
    apply_main_agent_decision,
    build_recruiter_summary,
    compute_criterion,
    compute_screening,
    resolve_role_scoring_profile,
)
from app.modules.screening.providers import (
    EvaluationEvidence,
    EvaluationEvidenceReference,
    EvaluationRequest,
    EvaluatorProcessingError,
    EvidenceCriticCriterionInput,
    EvidenceCriticIssue,
    EvidenceCriticOutput,
    EvidenceCriticRequest,
    FinalDecisionOutput,
    LLMEvaluationOutput,
    rating_to_score,
    validate_grounding,
)
from app.modules.screening.queue import claim_next_run, fail_run, recover_expired_runs
from app.modules.screening.schemas import (
    CandidateSmartMatchItem,
    ScreeningCreateRequest,
)
from app.modules.screening.service import (
    _career_advisory_details,
    _criterion_response,
    _ensure_observable_requirements,
    _evaluate_career_advisory,
    _evaluate_criteria,
    _load_career_evidence,
    _smart_match_response,
    get_candidate_screening_history,
    get_vacancy_ranking,
    redact_document_screening_evidence,
    smart_match_candidate,
)


def test_agno_compatible_deepseek_model_disables_reasoning_for_structured_output() -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_base_url="https://gateway.example.test/v1",
            openai_api_mode="chat_completions",
            screening_evaluator_model="deepseek-v4-flash",
            openai_reasoning_effort="low",
        )
    )

    model = evaluator._model()

    assert isinstance(model, OpenAIChat)
    assert model.reasoning_effort == "none"


@pytest.mark.asyncio
async def test_agno_gateway_retries_invalid_schema_with_direct_json_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_base_url="https://gateway.example.test/v1",
            openai_api_mode="chat_completions",
            screening_evaluator_model="deepseek-v4-flash",
        )
    )
    agent = evaluator._agent(
        name="Skill Evaluator",
        agent_id="skill-evaluator-test",
        role="Evaluate demonstrated skill depth and relevance",
        instructions=["Use only supplied evidence."],
        output_schema=SkillSpecialistOutput,
    )
    expected = SkillSpecialistOutput(
        **_grounded_fields(
            requirement="FastAPI",
            text="Built production services with FastAPI.",
            rating=4,
        ),
        skill="FastAPI",
        evidence_level=4,
    )
    calls: list[dict[str, Any]] = []

    def invalid_typed_content(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("Gateway returned prose instead of JSON")

    async def fallback(*_args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return expected

    monkeypatch.setattr(evaluator, "_typed_content", invalid_typed_content)
    monkeypatch.setattr(
        "app.modules.screening.agents.orchestrator.parse_structured_output",
        fallback,
    )

    result = await evaluator._run_typed(agent, '{"requirement":"FastAPI"}', SkillSpecialistOutput)

    assert result is expected
    assert calls[0]["gateway_extra_body"] == {"reasoning_effort": "none"}
    assert "Use only supplied evidence." in calls[0]["instructions"]


def test_criterion_response_exposes_specialist_provenance() -> None:
    criterion = ScreeningCriterionResult(
        id=90,
        organization_id=2,
        screening_run_id=10,
        vacancy_requirement_id=70,
        requirement_type="domain_knowledge",
        requirement_name="ERP workflows",
        is_required=True,
        weight=Decimal(10),
        match_status="matched",
        score=Decimal(9),
        maximum_score=Decimal(10),
        normalized_score=Decimal(90),
        confidence_score=Decimal(88),
        rule_score=None,
        semantic_score=Decimal(84),
        llm_score=Decimal(90),
        rubric_rating=4,
        score_dimension="domain",
        configured_weight=Decimal(10),
        reason="Conceptually equivalent procurement evidence was found.",
        missing_information_json=[],
        evaluation_method="semantic+llm",
        evaluation_details_json={
            "specialist_name": "domain_evaluator",
            "specialist_version": "domain-evaluator-v1",
            "specialist": {
                "target_domain": "ERP",
                "conceptual_domain_rating": 4,
            },
        },
        created_at=datetime.now(UTC),
    )
    criterion.evidence = []

    response = _criterion_response(criterion)

    assert response.specialist_name == "domain_evaluator"
    assert response.specialist_version == "domain-evaluator-v1"
    assert response.specialist_analysis == {
        "target_domain": "ERP",
        "conceptual_domain_rating": 4,
    }


def test_smart_match_selects_highest_score_with_confidence_tiebreaker() -> None:
    matches = [
        CandidateSmartMatchItem(
            vacancy_id=1,
            vacancy_title="Backend Engineer",
            run_id=10,
            status="completed",
            progress=100,
            final_score=Decimal("88.00"),
            competitiveness_score=Decimal("88.00"),
            eligibility_status="eligible",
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
            competitiveness_score=Decimal("88.00"),
            eligibility_status="eligible",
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
            competitiveness_score=Decimal("80.00"),
            eligibility_status="eligible",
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
            competitiveness_score=None,
            eligibility_status=None,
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


def _reference(
    *,
    chunk_id: int = 80,
    text: str = "Built and operated production APIs with FastAPI.",
    section: str = "experience",
    page: int = 2,
) -> EvaluationEvidenceReference:
    return EvaluationEvidenceReference(
        chunk_id=chunk_id,
        text=text,
        source_section=section,
        page=page,
        evidence_type="retrieved_cv_chunk",
        strength="moderate",
    )


def _grounded_fields(
    *,
    requirement: str,
    text: str,
    section: str = "experience",
    page: int = 2,
    status: str = "matched",
    rating: int = 4,
    confidence: float = 92,
) -> dict[str, Any]:
    reference = _reference(text=text, section=section, page=page)
    return {
        "requirement": requirement,
        "rating": rating,
        "match_status": status,
        "evidence": [reference]
        if status in {"matched", "partial", "contradictory"}
        else [],
        "contradictory_evidence": [reference] if status == "contradictory" else [],
        "confidence": confidence,
        "reason": "The cited CV evidence directly supports this assessment.",
        "missing_information": ["Scale of usage is not stated in the CV."],
    }


def _llm(
    *,
    status: str = "matched",
    requirement: str = "FastAPI",
    text: str = "Built and operated production APIs with FastAPI.",
    section: str = "experience",
    page: int = 2,
    rating: int = 4,
) -> LLMEvaluationOutput:
    return LLMEvaluationOutput(
        **_grounded_fields(
            requirement=requirement,
            text=text,
            section=section,
            page=page,
            status=status,
            rating=rating,
        )
    )


def test_evaluator_uses_deterministic_rubric_mapping() -> None:
    output = LLMEvaluationOutput(
        **_grounded_fields(
            requirement="FastAPI",
            text="Built and operated production APIs with FastAPI.",
            status="partial",
            rating=2,
            confidence=0.9,
        ),
    )

    assert output.rating == 2
    assert output.score == 50
    assert output.confidence == 90
    assert [rating_to_score(rating) for rating in range(6)] == [
        0,
        25,
        50,
        75,
        90,
        100,
    ]

    decision = FinalDecisionOutput(
        recommendation="good_match",
        confidence=0.86,
        requires_manual_review=False,
        reason="Evidence supports the guarded recommendation.",
    )
    assert decision.confidence == 86


def test_career_consistency_schema_forbids_gap_penalties() -> None:
    with pytest.raises(ValidationError, match="impact='none'"):
        CareerObservation(
            category="gap",
            observation="An eight-month period is not explained.",
            impact="unclear",
            recommendation="Clarify during interview if relevant.",
            evidence_chunk_ids=[80],
        )

    output = CareerConsistencySpecialistOutput(
        observations=[
            CareerObservation(
                category="gap",
                observation="An eight-month period is not explained.",
                impact="none",
                recommendation="Clarify during interview if relevant.",
                evidence_chunk_ids=[80],
            )
        ],
        progression_signal="unclear",
        requirement="Career chronology",
        confidence=0.8,
        match_status="partial",
        evidence=[_reference()],
        reason="The chronology contains an unexplained period without inferred impact.",
        missing_information=["The reason for the employment gap is not stated."],
    )

    assert output.confidence == 80
    assert output.observations[0].impact == "none"


def test_evidence_critic_schema_requires_status_to_match_issues() -> None:
    with pytest.raises(ValidationError, match="status must match"):
        EvidenceCriticOutput(
            validation_status="passed",
            issues=[
                EvidenceCriticIssue(
                    requirement_id=30,
                    specialist_name="skill_evaluator",
                    issue_type="unsupported_score",
                    reason="List-only evidence cannot support the current rating.",
                    recommended_max_rating=1,
                    evidence_chunk_ids=[80],
                )
            ],
            summary="Revision is required.",
        )


def test_evidence_critic_cannot_reference_evidence_outside_requirement() -> None:
    request = EvaluationRequest(
        requirement_type="skill",
        requirement_name="Docker",
        requirement_description="Professional Docker usage",
        minimum_value=None,
        unit=None,
        evidence=(EvaluationEvidence(80, 1, "skills", "Docker"),),
        requirement_id=30,
        is_required=True,
    )
    output = EvidenceCriticOutput(
        validation_status="revision_required",
        issues=[
            EvidenceCriticIssue(
                requirement_id=30,
                specialist_name="skill_evaluator",
                issue_type="unsupported_score",
                reason="The cited evidence is outside the supplied context.",
                recommended_max_rating=1,
                evidence_chunk_ids=[999],
            )
        ],
        summary="Revision is required.",
    )

    with pytest.raises(EvaluatorProcessingError, match="outside"):
        AgnoScreeningOrchestrator._validate_critic_output(
            output,
            EvidenceCriticRequest(
                criteria=(
                    EvidenceCriticCriterionInput(
                        request=request,
                        result=_llm(requirement="Docker", rating=4),
                    ),
                )
            ),
        )


def test_evidence_critic_canonicalizes_citations_to_requirement_context() -> None:
    request = EvaluationRequest(
        requirement_type="skill",
        requirement_name="Docker",
        requirement_description="Professional Docker usage",
        minimum_value=None,
        unit=None,
        evidence=(EvaluationEvidence(80, 1, "skills", "Docker"),),
        requirement_id=30,
        is_required=True,
    )
    output = EvidenceCriticOutput(
        validation_status="revision_required",
        issues=[
            EvidenceCriticIssue(
                requirement_id=30,
                specialist_name="changed_by_model",
                issue_type="unsupported_score",
                reason="The evidence does not support the rating.",
                recommended_max_rating=1,
                evidence_chunk_ids=[999, 80],
            )
        ],
        summary="Revision is required.",
    )
    critic_request = EvidenceCriticRequest(
        criteria=(
            EvidenceCriticCriterionInput(
                request=request,
                result=_llm(
                    requirement="Docker", rating=4
                ).attach_specialist_provenance(
                    name="skill_evaluator",
                    version="skill-evaluator-test",
                    details={},
                ),
            ),
        )
    )

    canonical = AgnoScreeningOrchestrator._canonicalize_critic_output(
        output,
        critic_request,
    )

    assert canonical.issues[0].evidence_chunk_ids == [80]
    assert canonical.issues[0].specialist_name == "skill_evaluator"
    AgnoScreeningOrchestrator._validate_critic_output(canonical, critic_request)


def test_evidence_critic_cannot_increase_specialist_rating() -> None:
    request = EvaluationRequest(
        requirement_type="skill",
        requirement_name="Docker",
        requirement_description="Professional Docker usage",
        minimum_value=None,
        unit=None,
        evidence=(EvaluationEvidence(80, 1, "skills", "Docker"),),
        requirement_id=30,
        is_required=True,
    )
    output = EvidenceCriticOutput(
        validation_status="revision_required",
        issues=[
            EvidenceCriticIssue(
                requirement_id=30,
                specialist_name="skill_evaluator",
                issue_type="unsupported_score",
                reason="The critic cap must never increase a rating.",
                recommended_max_rating=4,
                evidence_chunk_ids=[80],
            )
        ],
        summary="The invalid cap requires rejection.",
    )

    with pytest.raises(EvaluatorProcessingError, match="increase"):
        AgnoScreeningOrchestrator._validate_critic_output(
            output,
            EvidenceCriticRequest(
                criteria=(
                    EvidenceCriticCriterionInput(
                        request=request,
                        result=_llm(requirement="Docker", rating=1),
                    ),
                )
            ),
        )


@pytest.mark.asyncio
async def test_evidence_critic_routes_issue_back_to_specialist_and_caps_rating() -> (
    None
):
    requirement = _requirement(name="Docker")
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

    class Evaluator:
        def __init__(self) -> None:
            self.calls: list[EvaluationRequest] = []
            self.critic_calls = 0

        async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
            self.calls.append(request)
            return _llm(requirement=request.requirement_name, rating=4)

        async def critique(
            self, _request: EvidenceCriticRequest
        ) -> EvidenceCriticOutput:
            self.critic_calls += 1
            if self.critic_calls == 1:
                return EvidenceCriticOutput(
                    validation_status="revision_required",
                    issues=[
                        EvidenceCriticIssue(
                            requirement_id=requirement.id,
                            specialist_name="skill_evaluator",
                            issue_type="unsupported_score",
                            reason="Docker appears only in a skill list.",
                            recommended_max_rating=1,
                            evidence_chunk_ids=[80],
                        )
                    ],
                    summary="The skill rating requires revision.",
                )
            return EvidenceCriticOutput(
                validation_status="passed",
                issues=[],
                summary="The revised assessment is supported.",
            )

    evaluator = Evaluator()
    batch = await _evaluate_criteria(
        evaluator,  # type: ignore[arg-type]
        [_retrieval(requirement)],
        version,
        concurrency=1,
    )

    result = batch.evaluations[requirement.id]
    assert len(evaluator.calls) == 2
    assert evaluator.calls[1].critic_feedback
    assert result.rating == 1
    assert result.match_status == "partial"
    assert batch.critic_details["status"] == "revision_applied"
    assert "Docker appears only in a skill list" not in str(batch.critic_details)


@pytest.mark.asyncio
async def test_unresolved_critic_issue_forces_manual_review() -> None:
    requirement = _requirement(name="Docker")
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

    class Evaluator:
        async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
            return _llm(requirement=request.requirement_name, rating=4)

        async def critique(
            self, _request: EvidenceCriticRequest
        ) -> EvidenceCriticOutput:
            return EvidenceCriticOutput(
                validation_status="revision_required",
                issues=[
                    EvidenceCriticIssue(
                        requirement_id=requirement.id,
                        specialist_name="skill_evaluator",
                        issue_type="unsupported_score",
                        reason="Professional usage remains unsupported.",
                        recommended_max_rating=1,
                        evidence_chunk_ids=[80],
                    )
                ],
                summary="The issue remains unresolved.",
            )

    batch = await _evaluate_criteria(
        Evaluator(),  # type: ignore[arg-type]
        [_retrieval(requirement)],
        version,
        concurrency=1,
    )

    result = batch.evaluations[requirement.id]
    assert result.rating == 1
    assert result.match_status == "manual_review"
    assert batch.critic_details["status"] == "manual_review_required"


def test_historical_culture_fit_requirement_is_blocked_before_screening() -> None:
    version = VacancyRequirementVersion(
        id=20,
        organization_id=2,
        vacancy_id=1,
        version_number=1,
        status="published",
        source_type="text",
        schema_version="vacancy-requirements-v1",
    )
    version.requirements = [_requirement(name="Culture fit")]

    with pytest.raises(screening_service.ScreeningStateError) as exc_info:
        _ensure_observable_requirements(version)

    assert exc_info.value.code == "prohibited_culture_fit_requirement"


def test_recruiter_summary_explains_scores_gaps_unknowns_and_questions() -> None:
    requirement = _requirement(name="FastAPI")
    criterion = compute_criterion(
        requirement,
        _retrieval(requirement),
        _profile(),
        _llm(requirement="FastAPI", rating=4),
        Settings(),
    )
    result = compute_screening(
        (criterion,),
        Settings(),
        vacancy_title="Backend Engineer",
    )
    summary = build_recruiter_summary(result, None)

    assert summary["candidate_summary"]["final_score"] == result.final_score
    assert summary["category_scores"]
    assert summary["strong_matches"][0]["requirement"] == "FastAPI"
    assert "unknowns" in summary
    assert "interview_questions" in summary


def test_screening_run_model_tracks_agno_orchestration_provenance() -> None:
    run_columns = ScreeningRun.__table__.c
    criterion_columns = ScreeningCriterionResult.__table__.c
    evidence_columns = ScreeningEvidence.__table__.c

    assert run_columns.orchestrator_version.type.length == 120
    assert run_columns.critic_version.type.length == 120
    assert run_columns.orchestration_details_json.nullable is False
    assert run_columns.evidence_critic_json.nullable is False
    assert run_columns.recruiter_summary_json.nullable is False
    assert run_columns.competitiveness_score.nullable is True
    assert run_columns.eligibility_status.type.length == 32
    assert run_columns.confidence_details_json.nullable is False
    assert run_columns.scoring_dimensions_json.nullable is False
    assert criterion_columns.rubric_rating.nullable is True
    assert criterion_columns.missing_information_json.nullable is False
    assert criterion_columns.score_dimension.nullable is False
    assert criterion_columns.configured_weight.nullable is False
    assert evidence_columns.evidence_type.type.length == 120
    assert evidence_columns.evidence_type.nullable is False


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


def _criterion_stub(
    requirement: VacancyRequirement, normalized_score: float = 90
) -> Any:
    base_requirement = _requirement(999)
    base = compute_criterion(
        base_requirement,
        _retrieval(base_requirement),
        _profile(),
        _llm(),
        Settings(),
    )
    return replace(
        base,
        requirement=requirement,
        score=normalized_score * float(requirement.weight) / 100,
        maximum_score=float(requirement.weight),
        normalized_score=normalized_score,
        configured_weight=float(requirement.weight),
    )


def test_role_scoring_profiles_are_selected_deterministically() -> None:
    assert resolve_role_scoring_profile("Fullstack Engineer") == "software_engineering"
    assert resolve_role_scoring_profile("Project Manager") == "project_management"
    assert resolve_role_scoring_profile("ML Engineer") == "machine_learning"
    assert resolve_role_scoring_profile("Operations Specialist") == "general"


def test_fullstack_role_caps_dimension_weights_despite_extraction_weights() -> None:
    requirements = (
        _requirement(1, name="TypeScript", requirement_type="skill", weight=4),
        _requirement(
            2, name="Relevant experience", requirement_type="experience", weight=4
        ),
        _requirement(
            3, name="System architecture", requirement_type="responsibility", weight=4
        ),
        _requirement(
            4, name="Measured delivery impact", requirement_type="achievement", weight=4
        ),
        _requirement(
            5, name="ERP workflows", requirement_type="domain_knowledge", weight=4
        ),
        _requirement(
            6, name="Computer Science degree", requirement_type="education", weight=80
        ),
    )

    result = compute_screening(
        tuple(_criterion_stub(requirement) for requirement in requirements),
        Settings(screening_confidence_low=0),
        vacancy_title="Fullstack Engineer",
    )

    assert result.scoring_profile == "software_engineering"
    assert result.scoring_dimensions["effective_weights"] == {
        "skills": 30.0,
        "experience": 30.0,
        "architecture": 15.0,
        "achievement": 10.0,
        "domain": 10.0,
        "education": 5.0,
    }
    assert sum(item.maximum_score for item in result.criteria) == pytest.approx(100)
    education = next(
        item
        for item in result.criteria
        if item.requirement.requirement_type == "education"
    )
    assert education.configured_weight == 80
    assert education.maximum_score == 5


@pytest.mark.parametrize(
    ("title", "requirements", "expected_weights"),
    [
        (
            "Project Manager",
            (
                ("Project delivery", "experience"),
                ("Stakeholder communication", "responsibility"),
                ("Team leadership", "responsibility"),
                ("Roadmap planning", "custom"),
                ("Risk mitigation", "custom"),
                ("Financial services", "domain_knowledge"),
                ("Bachelor degree", "education"),
            ),
            {
                "project_delivery": 25.0,
                "stakeholder_management": 20.0,
                "leadership": 15.0,
                "planning": 15.0,
                "risk_management": 10.0,
                "domain": 10.0,
                "education": 5.0,
            },
        ),
        (
            "ML Engineer",
            (
                ("Machine learning model development", "skill"),
                ("Backend API engineering", "skill"),
                ("MLOps model deployment", "skill"),
                ("Relevant professional experience", "experience"),
                ("Measured project impact", "achievement"),
                ("Machine learning education", "education"),
            ),
            {
                "ml_engineering": 25.0,
                "software_engineering": 20.0,
                "production_ml": 20.0,
                "experience": 20.0,
                "achievement": 10.0,
                "education": 5.0,
            },
        ),
    ],
)
def test_role_specific_dimension_templates(
    title: str,
    requirements: tuple[tuple[str, str], ...],
    expected_weights: dict[str, float],
) -> None:
    criteria = tuple(
        _criterion_stub(
            _requirement(
                index,
                name=name,
                requirement_type=requirement_type,
                weight=round(100 / len(requirements)),
            )
        )
        for index, (name, requirement_type) in enumerate(requirements, start=1)
    )

    result = compute_screening(
        criteria,
        Settings(screening_confidence_low=0),
        vacancy_title=title,
    )

    assert result.scoring_dimensions["effective_weights"] == expected_weights
    assert sum(item.maximum_score for item in result.criteria) == pytest.approx(100)


def test_eligibility_is_separate_from_competitiveness() -> None:
    skill = _requirement(1, name="FastAPI", weight=45, required=False)
    experience = _requirement(
        2,
        name="Relevant professional experience",
        requirement_type="experience",
        weight=45,
        required=False,
    )
    availability = _requirement(
        3,
        name="Available for rotating on-call",
        requirement_type="availability",
        weight=10,
        required=True,
    )
    strong_skill = compute_criterion(
        skill,
        _retrieval(skill),
        _profile(),
        _llm(),
        Settings(),
    )
    strong_experience = compute_criterion(
        experience,
        _retrieval(experience),
        _profile(),
        _llm(requirement=experience.name),
        Settings(),
    )
    missing_availability = compute_criterion(
        availability,
        _retrieval(availability, found=False),
        _profile(),
        None,
        Settings(),
    )

    result = compute_screening(
        (strong_skill, strong_experience, missing_availability),
        Settings(screening_confidence_low=0),
        vacancy_title="Backend Engineer",
    )

    assert result.competitiveness_score > 90
    assert result.final_score == result.competitiveness_score
    assert result.eligibility_status == "not_eligible"
    assert result.must_have_met == 0
    assert result.must_have_total == 1
    assert result.critical_missing == ("Available for rotating on-call",)
    assert result.recommendation == "possible_match"


def test_confidence_exposes_all_deterministic_factors() -> None:
    first = _requirement(1, weight=50)
    second = _requirement(2, name="Kubernetes", weight=50)
    supported = compute_criterion(
        first,
        _retrieval(first),
        _profile(),
        _llm().model_copy(update={"missing_information": []}),
        Settings(),
    )
    unsupported = compute_criterion(
        second,
        _retrieval(second, found=False),
        _profile(),
        None,
        Settings(),
    )

    partial = compute_screening(
        (supported, unsupported),
        Settings(screening_confidence_low=0),
        vacancy_title="Backend Engineer",
    )
    complete = compute_screening(
        (supported, replace(supported, requirement=second)),
        Settings(screening_confidence_low=0),
        vacancy_title="Backend Engineer",
    )

    factors = partial.confidence_details["factors"]
    assert set(factors) == {
        "evidence_coverage",
        "evidence_quality",
        "date_clarity",
        "consistency",
        "impact_clarity",
        "information_completeness",
    }
    assert factors["evidence_coverage"] == 100
    assert partial.confidence_details["unknown_information_count"] == 0
    assert complete.confidence_score == partial.confidence_score


def test_structured_profile_cannot_claim_match_without_retrieved_evidence() -> None:
    requirement = _requirement()
    criterion = compute_criterion(
        requirement,
        _retrieval(requirement, found=False),
        _profile(),
        None,
        Settings(),
    )

    assert criterion.rule_score is None
    assert criterion.rubric_rating == 0
    assert criterion.normalized_score == 0
    assert criterion.match_status == "not_found"
    assert criterion.score == 0
    assert criterion.evidence == ()
    assert criterion.missing_information == (
        "No supporting CV evidence was retrieved.",
    )
    assert criterion.evaluation_details["rule"]["ignored_without_evidence"] is True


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
            return _llm(requirement=request.requirement_name)

    await _evaluate_criteria(
        Evaluator(),  # type: ignore[arg-type]
        (_retrieval(requirement),),
        version,
        concurrency=1,
    )

    assert requests[0].requirement_description == requirement.evidence


@pytest.mark.asyncio
async def test_production_screening_requires_evidence_critic() -> None:
    requirement = _requirement(name="FastAPI")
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

    class Evaluator:
        async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
            return _llm(requirement=request.requirement_name)

    with pytest.raises(EvaluatorProcessingError) as exc_info:
        await _evaluate_criteria(
            Evaluator(),  # type: ignore[arg-type]
            [_retrieval(requirement)],
            version,
            concurrency=1,
            critic_required=True,
        )

    assert exc_info.value.code == "screening_critic_not_available"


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
    assert criterion.rubric_rating == 4
    assert criterion.llm_score == pytest.approx(90)
    assert criterion.normalized_score == pytest.approx(95)
    assert criterion.llm_selected_ids == frozenset({80})
    assert result.final_score == pytest.approx(95)
    assert result.confidence_score != result.final_score
    assert result.recommendation == "strong_match"
    assert not result.requires_manual_review


def test_unknown_formal_education_does_not_force_zero_for_equivalent_evidence() -> None:
    profile = _profile()
    profile.education_level = None
    requirement = _requirement(
        requirement_type="education",
        name="Computer Science degree or equivalent experience",
    )

    criterion = compute_criterion(
        requirement,
        _retrieval(requirement),
        profile,
        _llm(),
        Settings(),
    )

    assert criterion.rule_score is None
    assert criterion.evaluation_details["rule"]["structured_match"] == "unknown"
    assert criterion.normalized_score > 80
    assert criterion.match_status == "matched"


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
    missing_requirement = _requirement(
        71,
        name="Available for rotating on-call",
        requirement_type="availability",
        weight=10,
        required=True,
    )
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

    assert result.final_score >= settings.screening_recommendation_good
    assert result.recommendation == "possible_match"


def test_skills_add_bonus_without_becoming_required_or_penalizing_absence() -> None:
    settings = Settings(screening_confidence_low=0)
    experience_requirement = _requirement(
        70,
        name="Relevant engineering experience",
        requirement_type="experience",
        weight=50,
        required=True,
    )
    missing_skill_requirement = _requirement(
        71,
        name="Kubernetes",
        requirement_type="skill",
        weight=25,
        required=True,
    )
    matched_skill_requirement = _requirement(
        72,
        name="FastAPI",
        requirement_type="skill",
        weight=25,
        required=True,
    )
    experience = _criterion_stub(experience_requirement, normalized_score=80)
    missing_skill = replace(
        _criterion_stub(missing_skill_requirement, normalized_score=0),
        match_status="not_found",
        score=0,
        evidence=(),
        missing_information=("No supporting CV evidence was retrieved.",),
    )
    matched_skill = _criterion_stub(matched_skill_requirement, normalized_score=90)

    baseline = compute_screening((experience,), settings)
    without_skill = compute_screening((experience, missing_skill), settings)
    with_skill = compute_screening((experience, matched_skill), settings)

    assert without_skill.final_score == baseline.final_score
    assert without_skill.confidence_score == baseline.confidence_score
    assert without_skill.eligibility_status == "eligible"
    assert without_skill.must_have_total == 1
    assert without_skill.critical_missing == ()
    assert with_skill.final_score > without_skill.final_score
    assert with_skill.scoring_dimensions["skill_bonus"] == {
        "base_score": 80.0,
        "awarded_points": 45.0,
        "matched_requirement_ids": [72],
    }
    summary = build_recruiter_summary(without_skill, None)
    assert summary["gaps"] == []
    assert all(
        "Kubernetes" not in question for question in summary["interview_questions"]
    )


def test_evaluator_rejects_unknown_or_missing_citations() -> None:
    evidence = (
        EvaluationEvidence(chunk_id=80, page=2, section="experience", text="evidence"),
    )
    with pytest.raises(EvaluatorProcessingError) as unknown:
        validate_grounding(
            _llm().model_copy(update={"evidence": [_reference(chunk_id=999)]}),
            evidence,
            requirement="FastAPI",
        )
    assert unknown.value.code == "screening_evaluator_invalid_citation"

    with pytest.raises(EvaluatorProcessingError) as missing:
        validate_grounding(
            _llm().model_copy(update={"evidence": []}),
            evidence,
            requirement="FastAPI",
        )
    assert missing.value.code == "screening_evaluator_missing_citation"

    with pytest.raises(EvaluatorProcessingError) as changed_metadata:
        validate_grounding(
            _llm().model_copy(
                update={
                    "evidence": [
                        _reference(text="Invented evidence not in source context")
                    ]
                }
            ),
            evidence,
            requirement="FastAPI",
        )
    assert changed_metadata.value.code == "screening_evaluator_evidence_mismatch"


def test_evaluator_rejects_nonzero_rating_without_evidence() -> None:
    output = LLMEvaluationOutput(
        requirement="FastAPI",
        rating=4,
        match_status="manual_review",
        confidence=20,
        reason="Evidence is unavailable.",
        missing_information=["No CV evidence is available."],
    )

    with pytest.raises(EvaluatorProcessingError) as unsupported:
        validate_grounding(output, (), requirement="FastAPI")

    assert unsupported.value.code == "screening_evaluator_unsupported_rating"


@pytest.mark.asyncio
async def test_agno_main_agent_calls_skill_specialist_as_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_api_mode="responses",
            screening_tool_call_mode="native",
        )
    )
    specialist_called = False

    async def fake_run(agent: Any, input_text: str, expected_type: type[Any]) -> Any:
        nonlocal specialist_called
        if expected_type is SkillSpecialistOutput:
            specialist_called = True
            assert "Built production services with FastAPI" in input_text
            return SkillSpecialistOutput(
                **_grounded_fields(
                    requirement="Production FastAPI experience",
                    text="Built production services with FastAPI.",
                    rating=4,
                ),
                skill="FastAPI",
                evidence_level=4,
                professional_usage_months=24,
                recency_months=2,
                contexts=["Production API development"],
                impact_evidence=[],
            )
        assert expected_type is LLMEvaluationOutput
        assert agent.tools and len(agent.tools) == 1
        await agent.tools[0]()
        return _llm(
            requirement="FastAPI",
            text="Built production services with FastAPI.",
        )

    monkeypatch.setattr(evaluator, "_run_typed", fake_run)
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

    assert specialist_called
    assert result.match_status == "matched"
    assert result.specialist_name == "skill_evaluator"
    assert result.specialist_details["requirement"] == "FastAPI"
    assert result.specialist_details["evidence_level"] == 4


@pytest.mark.asyncio
async def test_agno_compatible_gateway_invokes_specialist_without_native_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_base_url="https://gateway.example.test/v1",
            openai_api_mode="chat_completions",
        )
    )
    specialist_calls = 0

    async def fake_run(agent: Any, input_text: str, expected_type: type[Any]) -> Any:
        nonlocal specialist_calls
        if expected_type is SkillSpecialistOutput:
            specialist_calls += 1
            return SkillSpecialistOutput(
                **_grounded_fields(
                    requirement="FastAPI",
                    text="Built production services with FastAPI.",
                    rating=4,
                ),
                skill="FastAPI",
                evidence_level=4,
                professional_usage_months=24,
                recency_months=2,
                contexts=["Production API development"],
                impact_evidence=[],
            )
        assert expected_type is LLMEvaluationOutput
        assert not agent.tools
        synthesis = json.loads(input_text)
        assert synthesis["specialist_result"]["skill"] == "FastAPI"
        return _llm(
            requirement="FastAPI",
            text="Built production services with FastAPI.",
        )

    monkeypatch.setattr(evaluator, "_run_typed", fake_run)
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

    assert specialist_calls == 1
    assert result.specialist_details["invocation_mode"] == "application_tool"


@pytest.mark.asyncio
async def test_agno_main_agent_calls_experience_specialist_as_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            screening_tool_call_mode="native",
        )
    )

    async def fake_run(agent: Any, _input: str, expected_type: type[Any]) -> Any:
        if expected_type is ExperienceSpecialistOutput:
            return ExperienceSpecialistOutput(
                **_grounded_fields(
                    requirement="Backend API development",
                    text="Designed and maintained REST APIs.",
                    rating=4,
                ),
                relevant_experience_months=38,
                contribution_level="owner",
                dimensions=ExperienceDimensions(
                    relevant_duration=4,
                    role_similarity=4,
                    responsibility_similarity=4,
                    project_complexity=3,
                    ownership=4,
                    impact=3,
                    recency=4,
                    domain_similarity=3,
                ),
                analysis=[
                    ExperienceRequirementAnalysis(
                        job_requirement="Backend API development",
                        match_level="strong",
                        evidence_chunk_ids=[80],
                    )
                ],
            )
        assert expected_type is LLMEvaluationOutput
        assert agent.tools and len(agent.tools) == 1
        await agent.tools[0]()
        return _llm(
            requirement="Backend API development",
            text="Designed and maintained REST APIs.",
        )

    monkeypatch.setattr(evaluator, "_run_typed", fake_run)
    result = await evaluator.evaluate(
        EvaluationRequest(
            requirement_type="experience",
            requirement_name="Backend API development",
            requirement_description="Own production API delivery",
            minimum_value="3",
            unit="years",
            evidence=(
                EvaluationEvidence(
                    chunk_id=80,
                    page=2,
                    section="experience",
                    text="Designed and maintained REST APIs.",
                ),
            ),
        )
    )

    assert result.specialist_name == "experience_evaluator"
    assert result.specialist_details["relevant_experience_months"] == 38


@pytest.mark.asyncio
async def test_agno_main_agent_calls_education_specialist_as_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            screening_tool_call_mode="native",
        )
    )

    async def fake_run(agent: Any, _input: str, expected_type: type[Any]) -> Any:
        if expected_type is EducationSpecialistOutput:
            return EducationSpecialistOutput(
                **_grounded_fields(
                    requirement="Computer Science degree or equivalent experience",
                    text=("Four years of backend engineering and AWS certification."),
                    section="experience",
                    page=1,
                    rating=4,
                ),
                formal_education_rating=1,
                major_relevance_rating=1,
                coursework_project_rating=3,
                certification_rating=4,
                alternative_qualification_rating=4,
                experience_equivalence_rating=4,
                qualification_path="alternative",
            )
        assert expected_type is LLMEvaluationOutput
        assert agent.tools and len(agent.tools) == 1
        await agent.tools[0]()
        return _llm(
            requirement="Computer Science degree or equivalent experience",
            text="Four years of backend engineering and AWS certification.",
            page=1,
        )

    monkeypatch.setattr(evaluator, "_run_typed", fake_run)
    result = await evaluator.evaluate(
        EvaluationRequest(
            requirement_type="education",
            requirement_name="Computer Science degree or equivalent experience",
            requirement_description="Relevant formal or equivalent qualification",
            minimum_value=None,
            unit=None,
            evidence=(
                EvaluationEvidence(
                    chunk_id=80,
                    page=1,
                    section="experience",
                    text="Four years of backend engineering and AWS certification.",
                ),
            ),
        )
    )

    assert result.specialist_name == "education_evaluator"
    assert result.specialist_details["qualification_path"] == "alternative"
    assert result.specialist_details["rating"] == 4
    assert result.specialist_details["score"] == 90


@pytest.mark.asyncio
async def test_agno_main_agent_calls_achievement_specialist_as_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            screening_tool_call_mode="native",
        )
    )

    async def fake_run(agent: Any, _input: str, expected_type: type[Any]) -> Any:
        if expected_type is AchievementSpecialistOutput:
            return AchievementSpecialistOutput(
                **_grounded_fields(
                    requirement="Production performance impact",
                    text="Reduced API latency by 45% through query optimization.",
                    rating=4,
                ),
                achievements=[
                    AchievementEvidence(
                        description="Reduced API latency by 45%.",
                        impact_category="latency",
                        evidence_level=4,
                        quantified_metric="45% reduction",
                        relevance_rating=5,
                        evidence_chunk_ids=[80],
                    )
                ],
                highest_evidence_level=4,
            )
        assert expected_type is LLMEvaluationOutput
        assert agent.tools and len(agent.tools) == 1
        await agent.tools[0]()
        return _llm(
            requirement="Production performance impact",
            text="Reduced API latency by 45% through query optimization.",
        )

    monkeypatch.setattr(evaluator, "_run_typed", fake_run)
    result = await evaluator.evaluate(
        EvaluationRequest(
            requirement_type="achievement",
            requirement_name="Production performance impact",
            requirement_description="Demonstrated API performance improvement",
            minimum_value=None,
            unit=None,
            evidence=(
                EvaluationEvidence(
                    chunk_id=80,
                    page=2,
                    section="experience",
                    text="Reduced API latency by 45% through query optimization.",
                ),
            ),
        )
    )

    assert result.specialist_name == "achievement_evaluator"
    assert result.specialist_details["highest_evidence_level"] == 4
    assert result.specialist_details["rating"] == 4
    assert result.specialist_details["score"] == 90


@pytest.mark.asyncio
async def test_agno_main_agent_calls_domain_specialist_as_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            screening_tool_call_mode="native",
        )
    )

    async def fake_run(agent: Any, _input: str, expected_type: type[Any]) -> Any:
        if expected_type is DomainSpecialistOutput:
            return DomainSpecialistOutput(
                **_grounded_fields(
                    requirement="ERP",
                    text=(
                        "Built purchase-order approvals, inventory tracking, and "
                        "vendor management workflows."
                    ),
                    status="partial",
                    rating=4,
                ),
                target_domain="ERP",
                concepts=[
                    DomainConceptEvidence(
                        concept="procurement",
                        evidence_summary=(
                            "Built purchase-order approval and vendor workflows."
                        ),
                        match_basis="conceptual_equivalent",
                        relevance_rating=4,
                        evidence_chunk_ids=[80],
                    )
                ],
                direct_domain_rating=1,
                conceptual_domain_rating=4,
            )
        assert expected_type is LLMEvaluationOutput
        assert agent.tools and len(agent.tools) == 1
        await agent.tools[0]()
        return _llm(
            requirement="ERP",
            text=(
                "Built purchase-order approvals, inventory tracking, and "
                "vendor management workflows."
            ),
        )

    monkeypatch.setattr(evaluator, "_run_typed", fake_run)
    result = await evaluator.evaluate(
        EvaluationRequest(
            requirement_type="domain_knowledge",
            requirement_name="ERP",
            requirement_description="Enterprise business workflows",
            minimum_value=None,
            unit=None,
            evidence=(
                EvaluationEvidence(
                    chunk_id=80,
                    page=2,
                    section="experience",
                    text=(
                        "Built purchase-order approvals, inventory tracking, and "
                        "vendor management workflows."
                    ),
                ),
            ),
        )
    )

    assert result.specialist_name == "domain_evaluator"
    assert result.match_status == "matched"
    assert result.specialist_details["match_status"] == "matched"
    assert result.specialist_details["rating"] == 4
    assert result.specialist_details["score"] == 90
    assert result.specialist_details["concepts"][0]["match_basis"] == (
        "conceptual_equivalent"
    )


@pytest.mark.asyncio
async def test_agno_main_agent_calls_career_consistency_specialist_as_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            screening_tool_call_mode="native",
        )
    )

    async def fake_run(agent: Any, _input: str, expected_type: type[Any]) -> Any:
        if expected_type is CareerConsistencySpecialistOutput:
            return CareerConsistencySpecialistOutput(
                requirement="Neutral career chronology advisory",
                evidence=[
                    _reference(text="Engineer 2020-2022. Team Lead 2023-present.")
                ],
                confidence=86,
                match_status="matched",
                reason="Explicit responsibility growth is present; the gap is neutral.",
                missing_information=["The reason for the gap is not stated."],
                observations=[
                    CareerObservation(
                        category="career_progression",
                        observation="Progressed from engineer to team lead.",
                        impact="positive",
                        evidence_chunk_ids=[80],
                    ),
                    CareerObservation(
                        category="gap",
                        observation="An eight-month period is not explained.",
                        impact="none",
                        recommendation="Clarify during interview if relevant.",
                        evidence_chunk_ids=[80],
                    ),
                ],
                progression_signal="demonstrated",
            )
        assert expected_type is LLMEvaluationOutput
        assert agent.tools and len(agent.tools) == 1
        await agent.tools[0]()
        return _llm(
            requirement="Neutral career chronology advisory",
            text="Engineer 2020-2022. Team Lead 2023-present.",
        )

    monkeypatch.setattr(evaluator, "_run_typed", fake_run)
    result = await evaluator.evaluate(
        EvaluationRequest(
            requirement_type="career_consistency",
            requirement_name="Neutral career chronology advisory",
            requirement_description="Do not affect candidate score.",
            minimum_value=None,
            unit=None,
            evidence=(
                EvaluationEvidence(
                    chunk_id=80,
                    page=2,
                    section="experience",
                    text="Engineer 2020-2022. Team Lead 2023-present.",
                ),
            ),
        )
    )

    assert result.specialist_name == "career_consistency_evaluator"
    assert result.specialist_details["observations"][1]["impact"] == "none"


def test_achievement_specialist_rejects_citations_outside_bounded_evidence() -> None:
    output = AchievementSpecialistOutput(
        **_grounded_fields(
            requirement="Production performance impact",
            text="Reduced latency by 45%.",
            rating=4,
        ),
        achievements=[
            AchievementEvidence(
                description="Reduced latency by 45%.",
                impact_category="latency",
                evidence_level=4,
                quantified_metric="45% reduction",
                relevance_rating=5,
                evidence_chunk_ids=[999],
            )
        ],
        highest_evidence_level=4,
    )

    with pytest.raises(EvaluatorProcessingError, match="outside the supplied context"):
        AgnoScreeningOrchestrator._validate_specialist_grounding(
            output,
            (EvaluationEvidence(80, 2, "experience", "Reduced latency by 45%."),),
            "Production performance impact",
        )


def test_experience_specialist_rejects_nested_citation_outside_context() -> None:
    output = ExperienceSpecialistOutput(
        **_grounded_fields(
            requirement="Backend API ownership",
            text="Designed and maintained REST APIs.",
            rating=3,
        ),
        relevant_experience_months=None,
        contribution_level="primary_contributor",
        dimensions=ExperienceDimensions(
            relevant_duration=3,
            role_similarity=3,
            responsibility_similarity=3,
            project_complexity=3,
            ownership=3,
            impact=0,
            recency=0,
            domain_similarity=2,
        ),
        analysis=[
            ExperienceRequirementAnalysis(
                job_requirement="Backend API ownership",
                match_level="strong",
                evidence_chunk_ids=[999],
                missing_information="Exact ownership scope is not stated.",
            )
        ],
    )

    with pytest.raises(EvaluatorProcessingError, match="outside the supplied context"):
        AgnoScreeningOrchestrator._validate_specialist_grounding(
            output,
            (
                EvaluationEvidence(
                    80,
                    2,
                    "experience",
                    "Designed and maintained REST APIs.",
                ),
            ),
            "Backend API ownership",
        )


@pytest.mark.asyncio
async def test_career_advisory_evidence_is_bounded_and_organization_scoped() -> None:
    now = datetime.now(UTC)
    chunk = DocumentChunk(
        id=80,
        organization_id=2,
        candidate_id=5,
        document_id=10,
        document_index_id=70,
        generation=1,
        chunk_type="work_experience",
        section="experience",
        content="x" * 1200,
        content_hash="a" * 64,
        page_number=2,
        end_page_number=2,
        chunk_index=0,
        chunking_version="cv-section-v1",
        embedding_provider="openrouter",
        embedding_model="model",
        vector_store_id="chunk-80",
        metadata_json={},
        created_at=now,
    )

    class Session:
        statement: Any = None

        async def scalars(self, statement: Any) -> list[DocumentChunk]:
            self.statement = statement
            return [chunk]

    session = Session()
    evidence = await _load_career_evidence(
        session,  # type: ignore[arg-type]
        Settings(
            _env_file=None,
            screening_career_evidence_max_chunks=1,
            screening_career_evidence_max_chars=1000,
        ),
        _run(),
    )
    sql = str(session.statement.compile(dialect=postgresql.dialect()))

    assert len(evidence) == 1
    assert len(evidence[0].text) == 1000
    assert "document_chunks.organization_id" in sql
    assert "document_chunks.candidate_id" in sql
    assert "document_chunks.document_id" in sql
    assert "document_chunks.document_index_id" in sql
    assert "document_chunks.generation" in sql


def test_career_advisory_provenance_explicitly_does_not_affect_scoring() -> None:
    advisory = _llm().attach_specialist_provenance(
        name="career_consistency_evaluator",
        version="career-consistency-evaluator-v1",
        details={
            "observations": [
                {
                    "category": "gap",
                    "observation": "An eight-month period is unexplained.",
                    "impact": "none",
                }
            ]
        },
    )

    details = _career_advisory_details(advisory)

    assert details["affects_score"] is False
    assert details["affects_recommendation"] is False
    assert "score" not in details
    assert details["analysis"]["observations"][0]["impact"] == "none"


@pytest.mark.asyncio
async def test_career_advisory_failure_does_not_fail_scored_screening() -> None:
    class FailingEvaluator:
        async def evaluate(self, _request: EvaluationRequest) -> LLMEvaluationOutput:
            raise EvaluatorProcessingError(
                "screening_agent_schema_invalid",
                "safe failure",
                retryable=True,
            )

    details = await _evaluate_career_advisory(
        FailingEvaluator(),  # type: ignore[arg-type]
        (EvaluationEvidence(80, 2, "experience", "Backend Engineer, 2020-2022"),),
    )

    assert details == {
        "status": "unavailable",
        "failure_code": "screening_agent_schema_invalid",
        "retryable": True,
        "affects_score": False,
        "affects_recommendation": False,
    }


@pytest.mark.asyncio
async def test_agno_marks_unsupported_specialist_for_manual_review() -> None:
    evaluator = AgnoScreeningOrchestrator(Settings(_env_file=None))

    result = await evaluator.evaluate(
        EvaluationRequest(
            requirement_type="certification",
            requirement_name="AWS certification",
            requirement_description=None,
            minimum_value=None,
            unit=None,
            evidence=(
                EvaluationEvidence(
                    chunk_id=80,
                    page=1,
                    section="education",
                    text="Bachelor of Computer Science.",
                ),
            ),
        )
    )

    assert result.match_status == "manual_review"
    assert result.specialist_name == "unsupported_specialist"


def test_main_agent_decision_cannot_strengthen_deterministic_recommendation() -> None:
    settings = Settings(screening_confidence_low=0)
    requirement = _requirement()
    criterion = compute_criterion(
        requirement,
        _retrieval(requirement),
        _profile(),
        _llm(),
        settings,
    )
    deterministic = compute_screening((criterion,), settings)
    deterministic = replace(
        deterministic,
        final_score=68,
        competitiveness_score=68,
        confidence_score=80,
        confidence_level="high",
        recommendation="possible_match",
        requires_manual_review=False,
    )
    guarded = apply_main_agent_decision(
        deterministic,
        FinalDecisionOutput(
            recommendation="strong_match",
            confidence=95,
            requires_manual_review=False,
            reason="The candidate appears strong.",
        ),
        settings,
    )

    assert guarded.recommendation == "possible_match"
    assert guarded.confidence_score == 80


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


def test_agno_compatible_gateway_uses_guided_json_output() -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_base_url="https://gateway.example.test/v1",
            openai_api_mode="chat_completions",
        )
    )

    agent = evaluator._agent(
        name="Skill Evaluator",
        agent_id="skill-evaluator-test",
        role="Evaluate skills",
        instructions=["Return the supplied schema."],
        output_schema=SkillSpecialistOutput,
    )

    assert agent.use_json_mode is True
    assert agent.structured_outputs is False
    assert isinstance(agent.model, OpenAIChat)
    assert agent.model.strict_output is False


def test_agno_official_openai_uses_native_structured_output() -> None:
    evaluator = AgnoScreeningOrchestrator(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_base_url="https://api.openai.com/v1",
            openai_api_mode="chat_completions",
        )
    )

    agent = evaluator._agent(
        name="Skill Evaluator",
        agent_id="skill-evaluator-test",
        role="Evaluate skills",
        instructions=["Return the supplied schema."],
        output_schema=SkillSpecialistOutput,
    )

    assert agent.use_json_mode is False
    assert agent.structured_outputs is True
    assert isinstance(agent.model, OpenAIChat)
    assert agent.model.strict_output is True


def test_agno_canonicalizes_model_citation_metadata_from_backend_evidence() -> None:
    source = EvaluationEvidence(
        chunk_id=91,
        page=3,
        section="experience",
        text="Led production RAG delivery from 2023 to present.",
        evidence_type="experience_chunk",
        strength="strong",
    )
    output = CareerConsistencySpecialistOutput(
        requirement="changed by model",
        match_status="matched",
        evidence=[
            EvaluationEvidenceReference(
                chunk_id=91,
                text="Led production RAG delivery",
                source_section="work history",
                page=1,
                evidence_type="model_guess",
                strength="weak",
            )
        ],
        contradictory_evidence=[],
        confidence=80,
        reason="The chronology is explicit.",
        missing_information=[],
        observations=[],
        progression_signal="stable",
    )

    canonical = AgnoScreeningOrchestrator._canonicalize_output(
        output,
        "Neutral career chronology advisory",
        (source,),
    )

    reference = canonical.evidence[0]
    assert canonical.requirement == "Neutral career chronology advisory"
    assert reference.source_section == "experience"
    assert reference.page == 3
    assert reference.evidence_type == "experience_chunk"
    assert reference.strength == "strong"
    assert reference.text == "Led production RAG delivery"
    validate_grounding(
        canonical,
        (source,),
        requirement="Neutral career chronology advisory",
    )


def test_agno_replaces_paraphrased_citation_with_canonical_chunk_text() -> None:
    source = EvaluationEvidence(
        chunk_id=92,
        page=2,
        section="skills",
        text="Built Python and FastAPI services for a production RAG platform.",
        evidence_type="skill_chunk",
        strength="strong",
    )
    output = SkillSpecialistOutput(
        requirement="Python",
        match_status="matched",
        evidence=[
            EvaluationEvidenceReference(
                chunk_id=92,
                text="Developed production Python APIs for retrieval systems.",
                source_section="skills",
                page=2,
                evidence_type="skill_chunk",
                strength="strong",
            )
        ],
        contradictory_evidence=[],
        confidence=90,
        reason="The skill is demonstrated in production work.",
        missing_information=[],
        rating=4,
        skill="Python",
        evidence_level=4,
        contexts=["Production RAG platform"],
    )

    canonical = AgnoScreeningOrchestrator._canonicalize_output(
        output,
        "Python",
        (source,),
    )

    assert canonical.evidence[0].text == source.text
    validate_grounding(canonical, (source,), requirement="Python")


def test_achievement_output_derives_highest_evidence_level() -> None:
    output = AchievementSpecialistOutput(
        requirement="Measured production impact",
        match_status="not_found",
        evidence=[],
        contradictory_evidence=[],
        confidence=70,
        reason="No achievement was identified.",
        missing_information=["Quantified impact"],
        rating=0,
        achievements=[],
        highest_evidence_level=3,
    )

    assert output.highest_evidence_level == 0
