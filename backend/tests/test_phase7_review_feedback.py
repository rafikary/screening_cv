import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.core.settings import Settings
from app.models.audit import AuditLog
from app.models.feedback import ScreeningFeedback
from app.models.review import ScreeningDecision
from app.models.screening import (
    ScreeningCriterionResult,
    ScreeningEvidence,
    ScreeningRun,
)
from app.models.user import User
from app.modules.feedback.schemas import FeedbackCreateRequest
from app.modules.feedback.service import (
    EvaluationExportConfigurationError,
    FeedbackValidationError,
    _pseudonym,
    _sanitize_export_value,
    create_feedback,
    export_evaluation,
    redact_document_feedback,
)
from app.modules.reviews.schemas import (
    DecisionCreateRequest,
    ReviewBoardItem,
    ReviewBoardResponse,
    ReviewCriterionSummary,
)
from app.modules.reviews.service import (
    ReviewNotFoundError,
    ReviewStateError,
    create_decision,
    ensure_run_is_reviewable,
    get_review_board,
    load_owned_run,
)
from app.modules.screening.schemas import (
    ScreeningRankingItem,
    ScreeningRankingResponse,
)
from app.modules.screening.service import recruiter_summary_response


def _run(*, status: str = "completed", organization_id: int = 2) -> ScreeningRun:
    now = datetime.now(UTC)
    return ScreeningRun(
        id=90,
        organization_id=organization_id,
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
        progress=100,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        completed_at=now,
        final_score=Decimal(84),
        competitiveness_score=Decimal(84),
        eligibility_status="eligible",
        must_have_met=1,
        must_have_total=1,
        critical_missing_json=[],
        unclear_requirements_json=[],
        strengths_json=["FastAPI"],
        confidence_score=Decimal(76),
        confidence_details_json={"factors": {"evidence_coverage": 100}},
        confidence_level="high",
        recommendation="good_match",
        scoring_version="screening-score-v1",
        rule_version="screening-rules-v1",
        semantic_version="screening-semantic-v1",
        confidence_version="screening-confidence-v1",
        retrieval_version="candidate-retrieval-v1",
        query_version="criterion-query-v1",
        reranker_version="weighted-evidence-v1",
        prompt_version="evidence-evaluator-openai-v1",
        embedding_provider="openrouter",
        embedding_model="nemotron",
        evaluator_provider="openai",
        evaluator_model="gpt-5.6-terra",
        scoring_profile="software_engineering",
        scoring_dimensions_json={"effective_weights": {"skills": 100}},
        created_at=now,
        updated_at=now,
    )


def _criterion(run: ScreeningRun) -> ScreeningCriterionResult:
    now = datetime.now(UTC)
    criterion = ScreeningCriterionResult(
        id=80,
        organization_id=run.organization_id,
        screening_run_id=run.id,
        vacancy_requirement_id=30,
        requirement_type="skill",
        requirement_name="FastAPI",
        is_required=True,
        weight=Decimal(20),
        match_status="matched",
        score=Decimal(18),
        maximum_score=Decimal(20),
        normalized_score=Decimal(90),
        confidence_score=Decimal(88),
        rule_score=Decimal(100),
        semantic_score=Decimal(85),
        llm_score=Decimal(90),
        rubric_rating=4,
        score_dimension="skills",
        configured_weight=Decimal(20),
        reason="Grounded professional evidence.",
        missing_information_json=[],
        evaluation_method="rule+semantic+llm",
        evaluation_details_json={},
        created_at=now,
    )
    evidence = ScreeningEvidence(
        id=70,
        organization_id=run.organization_id,
        criterion_result_id=criterion.id,
        document_chunk_id=60,
        source_page=2,
        end_page=2,
        section="experience",
        quoted_text="Built FastAPI systems for customer@example.com +62 812 3456 7890.",
        matched_by_json=["dense", "keyword"],
        dense_score=Decimal("0.9"),
        keyword_score=Decimal(1),
        retrieval_score=Decimal("0.95"),
        reranker_score=Decimal("0.96"),
        evidence_strength=3,
        rank=1,
        llm_selected=True,
        created_at=now,
    )
    criterion.evidence = [evidence]
    run.criterion_results = [criterion]
    return criterion


def _actor(organization_id: int = 2) -> User:
    return User(
        id=7,
        organization_id=organization_id,
        email="reviewer@example.com",
        full_name="Reviewer",
        role="reviewer",
        is_active=True,
    )


def test_recruiter_summary_hydrates_canonical_evidence_and_respects_redaction() -> None:
    run = _run()
    criterion = _criterion(run)
    run.recruiter_summary_json = {
        "schema_version": "recruiter-summary-v1",
        "candidate_summary": {
            "final_score": 84,
            "competitiveness_score": 84,
            "eligibility": "eligible",
            "recommendation": "good_match",
            "confidence": 76,
        },
        "category_scores": {"skills": 90},
        "strong_matches": [
            {"requirement_id": 30, "requirement": "FastAPI"}
        ],
        "gaps": [],
        "unknowns": [],
        "interview_questions": [],
        "decision_explanation": "Grounded professional evidence.",
    }

    summary = recruiter_summary_response(run)
    assert summary is not None
    assert summary.strong_matches[0].evidence == criterion.evidence[0].quoted_text

    criterion.evidence[0].quoted_text = None
    summary = recruiter_summary_response(run)
    assert summary is not None
    assert summary.strong_matches[0].evidence is None


class MutationSession:
    def __init__(self, scalar_results: list[object | None]) -> None:
        self.scalar_results = scalar_results
        self.added: list[object] = []
        self.commits = 0

    async def scalar(self, _statement: object) -> object | None:
        return self.scalar_results.pop(0)

    def add(self, value: object) -> None:
        self.added.append(value)

    async def flush(self) -> None:
        now = datetime.now(UTC)
        for item in self.added:
            if isinstance(item, ScreeningDecision) and item.id is None:
                item.id = 501
                item.created_at = now
            if isinstance(item, ScreeningFeedback) and item.id is None:
                item.id = 601
                item.created_at = now

    async def commit(self) -> None:
        self.commits += 1


def test_phase7_tables_enforce_append_only_contracts() -> None:
    decision_sql = str(
        CreateTable(ScreeningDecision.__table__).compile(dialect=postgresql.dialect())
    )
    feedback_sql = str(
        CreateTable(ScreeningFeedback.__table__).compile(dialect=postgresql.dialect())
    )

    assert "screening_decision_value_allowed" in decision_sql
    assert "previous_decision_id" in decision_sql
    assert "screening_feedback_type_allowed" in feedback_sql
    assert "screening_feedback_criterion_required" in feedback_sql
    assert "ON DELETE RESTRICT" in feedback_sql


def test_feedback_schema_validates_target_specific_corrections() -> None:
    payload = FeedbackCreateRequest(
        feedback_type="match_correction",
        criterion_result_id=80,
        field_name="match_status",
        original_value="not_found",
        corrected_value="matched",
        comment="Evidence confirms professional use.",
    )
    assert payload.corrected_value == "matched"

    with pytest.raises(ValidationError, match="criterion_result_id"):
        FeedbackCreateRequest(
            feedback_type="match_correction",
            field_name="match_status",
            original_value="not_found",
            corrected_value="matched",
            comment="Missing criterion.",
        )
    with pytest.raises(ValidationError, match="between 0 and 100"):
        FeedbackCreateRequest(
            feedback_type="score_correction",
            criterion_result_id=80,
            field_name="normalized_score",
            original_value=40,
            corrected_value=120,
            comment="Out of range.",
        )


def test_only_terminal_live_sources_are_reviewable() -> None:
    ensure_run_is_reviewable(_run())

    with pytest.raises(ReviewStateError) as active:
        ensure_run_is_reviewable(_run(status="processing"))
    assert active.value.code == "screening_run_not_reviewable"

    deleted = _run()
    deleted.source_deleted_at = datetime.now(UTC)
    with pytest.raises(ReviewStateError) as removed:
        ensure_run_is_reviewable(deleted)
    assert removed.value.code == "screening_source_deleted"


@pytest.mark.asyncio
async def test_run_lookup_is_organization_scoped() -> None:
    class CaptureSession:
        statement: object | None = None

        async def scalar(self, statement: object) -> None:
            self.statement = statement

    session = CaptureSession()
    with pytest.raises(ReviewNotFoundError):
        await load_owned_run(
            session,  # type: ignore[arg-type]
            99,
            90,
        )

    assert session.statement is not None
    sql = str(
        session.statement.compile(  # type: ignore[union-attr]
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "screening_runs.organization_id = 99" in sql
    assert "screening_runs.id = 90" in sql


@pytest.mark.asyncio
async def test_decisions_append_history_and_keep_ai_recommendation_separate() -> None:
    run = _run()
    previous = ScreeningDecision(
        id=500,
        organization_id=2,
        screening_run_id=run.id,
        actor_user_id=7,
        decision="hold",
        rationale="Awaiting review.",
        created_at=datetime.now(UTC),
    )
    session = MutationSession([_actor(), run, previous])

    response = await create_decision(
        session,  # type: ignore[arg-type]
        2,
        run.id,
        7,
        DecisionCreateRequest(
            decision="interview",
            rationale="Evidence and confidence justify an interview.",
        ),
    )

    decisions = [item for item in session.added if isinstance(item, ScreeningDecision)]
    audits = [item for item in session.added if isinstance(item, AuditLog)]
    assert response.ai_recommendation == "good_match"
    assert response.hr_decision == "interview"
    assert response.previous_decision_id == previous.id
    assert previous.decision == "hold"
    assert len(decisions) == 1
    assert audits[0].action == "screening_decision.created"
    assert "rationale" not in audits[0].metadata_json
    assert session.commits == 1


@pytest.mark.asyncio
async def test_feedback_rejects_cross_run_criterion_reference() -> None:
    run = _run()
    session = MutationSession([_actor(), run, None])

    with pytest.raises(FeedbackValidationError) as error:
        await create_feedback(
            session,  # type: ignore[arg-type]
            Settings(_env_file=None),
            2,
            run.id,
            7,
            FeedbackCreateRequest(
                feedback_type="match_correction",
                criterion_result_id=999,
                field_name="match_status",
                original_value="not_found",
                corrected_value="matched",
                comment="Criterion belongs to a different run.",
            ),
        )

    assert error.value.code == "feedback_criterion_invalid"
    assert not session.added


@pytest.mark.asyncio
async def test_feedback_is_persisted_without_mutating_screening_result() -> None:
    run = _run()
    criterion = _criterion(run)
    evidence = criterion.evidence[0]
    session = MutationSession([_actor(), run, criterion, evidence])

    response = await create_feedback(
        session,  # type: ignore[arg-type]
        Settings(_env_file=None),
        2,
        run.id,
        7,
        FeedbackCreateRequest(
            feedback_type="evidence_correction",
            criterion_result_id=criterion.id,
            evidence_id=evidence.id,
            field_name="section",
            original_value="experience",
            corrected_value="projects",
            comment="The evidence is from a project section.",
        ),
    )

    assert response.corrected_value == "projects"
    assert criterion.match_status == "matched"
    assert evidence.section == "experience"
    assert any(
        isinstance(item, AuditLog) and item.action == "screening_feedback.created"
        for item in session.added
    )


@pytest.mark.asyncio
async def test_feedback_rejects_stale_original_and_protected_extraction_field() -> None:
    run = _run()
    criterion = _criterion(run)
    stale_session = MutationSession([_actor(), run, criterion])
    with pytest.raises(FeedbackValidationError) as stale:
        await create_feedback(
            stale_session,  # type: ignore[arg-type]
            Settings(_env_file=None),
            2,
            run.id,
            7,
            FeedbackCreateRequest(
                feedback_type="match_correction",
                criterion_result_id=criterion.id,
                field_name="match_status",
                original_value="not_found",
                corrected_value="partial",
                comment="This browser used an old snapshot.",
            ),
        )
    assert stale.value.code == "feedback_original_stale"

    protected_session = MutationSession([_actor(), run])
    with pytest.raises(FeedbackValidationError) as protected:
        await create_feedback(
            protected_session,  # type: ignore[arg-type]
            Settings(_env_file=None),
            2,
            run.id,
            7,
            FeedbackCreateRequest(
                feedback_type="extraction_correction",
                field_name="age",
                original_value=None,
                corrected_value=30,
                comment="Protected traits cannot enter the correction dataset.",
            ),
        )
    assert protected.value.code == "feedback_extraction_field_invalid"


@pytest.mark.asyncio
async def test_ranking_feedback_uses_current_compatible_rank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()
    ranking = ScreeningRankingResponse(
        vacancy_id=run.vacancy_id,
        requirement_version_id=run.requirement_version_id,
        requirement_version=run.requirement_version_number,
        scoring_version=run.scoring_version,
        items=[
            ScreeningRankingItem(
                rank=1,
                run_id=run.id,
                candidate_id=run.candidate_id,
                candidate_name="Candidate A",
                document_id=run.candidate_document_id,
                final_score=Decimal(84),
                competitiveness_score=Decimal(84),
                eligibility_status="eligible",
                confidence_score=Decimal(76),
                confidence_level="high",
                recommendation="good_match",
                completed_at=datetime.now(UTC),
            )
        ],
    )

    async def fake_ranking(
        *_args: object, **_kwargs: object
    ) -> ScreeningRankingResponse:
        return ranking

    monkeypatch.setattr(
        "app.modules.feedback.service.get_vacancy_ranking",
        fake_ranking,
    )
    session = MutationSession([_actor(), run])
    response = await create_feedback(
        session,  # type: ignore[arg-type]
        Settings(_env_file=None),
        2,
        run.id,
        7,
        FeedbackCreateRequest(
            feedback_type="ranking_correction",
            field_name="rank",
            original_value=1,
            corrected_value=2,
            comment="Candidate should be reviewed after another profile.",
        ),
    )

    assert response.original_value == 1
    assert response.corrected_value == 2


class BoardSession:
    def __init__(
        self,
        runs: list[ScreeningRun],
        decisions: list[ScreeningDecision],
        feedback_counts: list[tuple[int, int]],
    ) -> None:
        self.scalar_batches: list[list[object]] = [runs, decisions]
        self.feedback_counts = feedback_counts

    async def scalars(self, _statement: object) -> list[object]:
        return self.scalar_batches.pop(0)

    async def execute(self, _statement: object) -> list[tuple[int, int]]:
        return self.feedback_counts


@pytest.mark.asyncio
async def test_review_board_combines_candidate_criteria_decision_and_feedback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()
    _criterion(run)
    now = datetime.now(UTC)
    ranking = ScreeningRankingResponse(
        vacancy_id=1,
        requirement_version_id=20,
        requirement_version=1,
        scoring_version="screening-score-v1",
        items=[
            ScreeningRankingItem(
                rank=1,
                run_id=run.id,
                candidate_id=run.candidate_id,
                candidate_name="Candidate A",
                document_id=run.candidate_document_id,
                final_score=Decimal(84),
                competitiveness_score=Decimal(84),
                eligibility_status="eligible",
                confidence_score=Decimal(76),
                confidence_level="high",
                recommendation="good_match",
                completed_at=now,
            )
        ],
    )

    async def fake_ranking(
        *_args: object, **_kwargs: object
    ) -> ScreeningRankingResponse:
        return ranking

    monkeypatch.setattr(
        "app.modules.reviews.service.get_vacancy_ranking",
        fake_ranking,
    )
    decision = ScreeningDecision(
        id=500,
        organization_id=2,
        screening_run_id=run.id,
        actor_user_id=7,
        decision="interview",
        rationale="Proceed.",
        created_at=now,
    )
    session = BoardSession([run], [decision], [(run.id, 2)])

    board = await get_review_board(
        session,  # type: ignore[arg-type]
        Settings(_env_file=None),
        2,
        1,
        limit=50,
        offset=0,
    )

    assert board.total == 1
    assert board.items[0].ai_recommendation == "good_match"
    assert board.items[0].hr_decision == "interview"
    assert board.items[0].feedback_count == 2
    assert board.items[0].criteria[0].evidence_count == 1


def test_export_pseudonyms_are_stable_and_values_are_redacted() -> None:
    assert _pseudonym("key", "candidate", 2, 5) == _pseudonym("key", "candidate", 2, 5)
    assert _pseudonym("key", "candidate", 2, 5) != _pseudonym("key", "candidate", 3, 5)
    assert (
        _sanitize_export_value("Contact customer@example.com or +62 812 3456 7890")
        == "Contact [redacted-email] or [redacted-phone]"
    )
    assert (
        _sanitize_export_value(
            "Candidate A",
            field_name="display_name",
        )
        == "[redacted]"
    )
    assert (
        _sanitize_export_value(
            "Candidate A has corrected experience.",
            field_name="summary",
            sensitive_terms=("Candidate A",),
        )
        == "[redacted-name] has corrected experience."
    )


@pytest.mark.asyncio
async def test_export_requires_pseudonymization_key() -> None:
    with pytest.raises(EvaluationExportConfigurationError):
        await export_evaluation(
            MutationSession([_actor()]),  # type: ignore[arg-type]
            Settings(_env_file=None, evaluation_export_hmac_key=None),
            2,
            1,
            7,
            limit=100,
            offset=0,
        )


@pytest.mark.asyncio
async def test_document_deletion_redacts_feedback_values_and_is_scoped() -> None:
    class Session:
        def __init__(self) -> None:
            self.statements: list[object] = []

        async def execute(self, statement: object) -> None:
            self.statements.append(statement)

    session = Session()
    await redact_document_feedback(
        session,  # type: ignore[arg-type]
        2,
        10,
        now=datetime.now(UTC),
    )

    assert len(session.statements) == 2
    sql = "\n".join(
        str(
            statement.compile(  # type: ignore[union-attr]
                dialect=postgresql.dialect()
            )
        )
        for statement in session.statements
    )
    assert "UPDATE screening_feedback" in sql
    assert "screening_feedback.organization_id" in sql
    assert "screening_runs.organization_id" in sql
    assert "screening_runs.candidate_document_id" in sql
    assert "original_value_json" in sql
    assert "corrected_value_json" in sql
    assert "UPDATE screening_decisions" in sql
    assert "rationale" in sql
    assert "redacted_at" in sql


class ExportSession:
    def __init__(
        self,
        actor: User,
        runs: list[ScreeningRun],
        feedback: list[ScreeningFeedback],
    ) -> None:
        self.actor = actor
        self.scalar_batches: list[list[object]] = [runs, feedback]
        self.added: list[object] = []
        self.commits = 0

    async def scalar(self, _statement: object) -> User:
        return self.actor

    async def scalars(self, _statement: object) -> list[object]:
        return self.scalar_batches.pop(0)

    def add(self, value: object) -> None:
        self.added.append(value)

    async def commit(self) -> None:
        self.commits += 1


@pytest.mark.asyncio
async def test_evaluation_export_excludes_identity_and_raw_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()
    criterion = _criterion(run)
    now = datetime.now(UTC)
    board = ReviewBoardResponse(
        vacancy_id=1,
        requirement_version_id=20,
        requirement_version=1,
        scoring_version=run.scoring_version,
        items=[
            ReviewBoardItem(
                rank=1,
                run_id=run.id,
                candidate_id=run.candidate_id,
                candidate_name="Candidate A",
                document_id=run.candidate_document_id,
                final_score=Decimal(84),
                competitiveness_score=Decimal(84),
                eligibility_status="eligible",
                must_have_met=1,
                must_have_total=1,
                critical_missing=[],
                unclear_requirements=[],
                strengths=["FastAPI"],
                confidence_score=Decimal(76),
                confidence_level="high",
                ai_recommendation="good_match",
                hr_decision="interview",
                decision_rationale="Proceed.",
                decision_actor_user_id=7,
                decision_created_at=now,
                feedback_count=1,
                completed_at=now,
                criteria=[
                    ReviewCriterionSummary(
                        criterion_result_id=criterion.id,
                        requirement_id=criterion.vacancy_requirement_id,
                        requirement_type="skill",
                        requirement_name="FastAPI",
                        is_required=True,
                        weight=Decimal(20),
                        match_status="matched",
                        normalized_score=Decimal(90),
                        confidence_score=Decimal(88),
                        score_dimension="skills",
                        configured_weight=Decimal(20),
                        evidence_count=1,
                    )
                ],
            )
        ],
        total=1,
        limit=200,
        offset=0,
    )

    async def fake_board(*_args: object, **_kwargs: object) -> ReviewBoardResponse:
        return board

    monkeypatch.setattr(
        "app.modules.feedback.service.get_review_board",
        fake_board,
    )
    feedback = ScreeningFeedback(
        id=601,
        organization_id=2,
        screening_run_id=run.id,
        criterion_result_id=criterion.id,
        actor_user_id=7,
        feedback_type="extraction_correction",
        field_name="email",
        original_value_json="old@example.com",
        corrected_value_json="new@example.com",
        comment="Correct contact.",
        created_at=now,
    )
    session = ExportSession(_actor(), [run], [feedback])

    exported = await export_evaluation(
        session,  # type: ignore[arg-type]
        Settings(
            _env_file=None,
            evaluation_export_hmac_key="server-only-export-key",
        ),
        2,
        1,
        7,
        limit=200,
        offset=0,
    )

    serialized = json.dumps(exported.model_dump(mode="json")).lower()
    assert exported.items[0].feedback[0].corrected_value == "[redacted]"
    assert exported.items[0].criteria[0].evidence_strengths == [3]
    assert "candidate a" not in serialized
    assert "example.com" not in serialized
    assert "built fastapi" not in serialized
    assert "quoted_text" not in serialized
    assert "document_id" not in serialized
    assert any(
        isinstance(item, AuditLog) and item.action == "evaluation_export.created"
        for item in session.added
    )
    assert session.commits == 1
