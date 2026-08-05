from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class ScreeningRun(TimestampMixin, Base):
    __tablename__ = "screening_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'processing', 'completed', 'manual_review', 'failed', 'cancelled')",
            name="screening_run_status_allowed",
        ),
        CheckConstraint(
            "progress >= 0 AND progress <= 100", name="screening_run_progress_range"
        ),
        CheckConstraint("attempt_count >= 0", name="screening_run_attempt_nonnegative"),
        CheckConstraint("max_attempts > 0", name="screening_run_max_attempts_positive"),
        CheckConstraint(
            "document_generation > 0", name="screening_run_generation_positive"
        ),
        CheckConstraint(
            "index_version > 0", name="screening_run_index_version_positive"
        ),
        CheckConstraint(
            "requirement_version_number > 0",
            name="screening_run_requirement_version_positive",
        ),
        CheckConstraint(
            "evidence_top_k > 0", name="screening_run_evidence_top_k_positive"
        ),
        CheckConstraint(
            "final_score IS NULL OR (final_score >= 0 AND final_score <= 100)",
            name="screening_run_final_score_range",
        ),
        CheckConstraint(
            "competitiveness_score IS NULL OR "
            "(competitiveness_score >= 0 AND competitiveness_score <= 100)",
            name="screening_run_competitiveness_range",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 100)",
            name="screening_run_confidence_range",
        ),
        CheckConstraint(
            "recommendation IS NULL OR recommendation IN "
            "('strong_match', 'good_match', 'possible_match', 'low_match', 'manual_review')",
            name="screening_run_recommendation_allowed",
        ),
        CheckConstraint(
            "confidence_level IS NULL OR confidence_level IN "
            "('high', 'medium', 'low', 'manual_review_required')",
            name="screening_run_confidence_level_allowed",
        ),
        CheckConstraint(
            "eligibility_status IS NULL OR eligibility_status IN "
            "('eligible', 'needs_review', 'not_eligible')",
            name="screening_run_eligibility_status_allowed",
        ),
        CheckConstraint(
            "must_have_met IS NULL OR must_have_met >= 0",
            name="screening_run_must_have_met_nonnegative",
        ),
        CheckConstraint(
            "must_have_total IS NULL OR must_have_total >= 0",
            name="screening_run_must_have_total_nonnegative",
        ),
        CheckConstraint(
            "must_have_met IS NULL OR must_have_total IS NULL OR "
            "must_have_met <= must_have_total",
            name="screening_run_must_have_count_valid",
        ),
        Index(
            "ux_screening_runs_active_candidate",
            "vacancy_id",
            "candidate_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
        Index(
            "ix_screening_runs_claim",
            "status",
            "available_at",
            "lease_expires_at",
        ),
        Index(
            "ix_screening_runs_organization_vacancy", "organization_id", "vacancy_id"
        ),
        Index(
            "ix_screening_runs_organization_candidate",
            "organization_id",
            "candidate_id",
        ),
        Index(
            "ix_screening_runs_ranking",
            "organization_id",
            "vacancy_id",
            "requirement_version_id",
            "scoring_version",
            "completed_at",
        ),
        Index("ix_screening_runs_retry_of", "retry_of_run_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    vacancy_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vacancies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidates.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_documents.id", ondelete="RESTRICT"),
        nullable=False,
    )
    requirement_version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vacancy_requirement_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_profile_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("candidate_profiles.id", ondelete="SET NULL"),
    )
    document_index_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("document_indexes.id", ondelete="SET NULL"),
    )
    retry_of_run_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("screening_runs.id", ondelete="SET NULL"),
    )
    document_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    index_version: Mapped[int] = mapped_column(Integer, nullable=False)
    requirement_version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="queued", server_default="queued"
    )
    progress: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    locked_by: Mapped[str | None] = mapped_column(String(160))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_message: Mapped[str | None] = mapped_column(Text)
    final_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    competitiveness_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    eligibility_status: Mapped[str | None] = mapped_column(String(32))
    must_have_met: Mapped[int | None] = mapped_column(Integer)
    must_have_total: Mapped[int | None] = mapped_column(Integer)
    critical_missing_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
    )
    unclear_requirements_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
    )
    strengths_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
    )
    confidence_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    confidence_level: Mapped[str | None] = mapped_column(String(64))
    recommendation: Mapped[str | None] = mapped_column(String(64))
    scoring_version: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(64), nullable=False)
    semantic_version: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence_version: Mapped[str] = mapped_column(String(64), nullable=False)
    retrieval_version: Mapped[str] = mapped_column(String(64), nullable=False)
    query_version: Mapped[str] = mapped_column(String(64), nullable=False)
    reranker_version: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(120), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    evaluator_provider: Mapped[str] = mapped_column(String(120), nullable=False)
    evaluator_model: Mapped[str] = mapped_column(String(200), nullable=False)
    orchestrator_version: Mapped[str | None] = mapped_column(String(120))
    critic_version: Mapped[str | None] = mapped_column(String(120))
    scoring_profile: Mapped[str | None] = mapped_column(String(80))
    scoring_dimensions_json: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    confidence_details_json: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    evidence_critic_json: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    recruiter_summary_json: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    orchestration_details_json: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
    )

    criterion_results: Mapped[list["ScreeningCriterionResult"]] = relationship(
        back_populates="screening_run",
        cascade="all, delete-orphan",
        order_by="ScreeningCriterionResult.id",
    )


class ScreeningCriterionResult(Base):
    __tablename__ = "screening_criterion_results"
    __table_args__ = (
        UniqueConstraint(
            "screening_run_id",
            "vacancy_requirement_id",
            name="uq_screening_criterion_run_requirement",
        ),
        CheckConstraint(
            "match_status IN ('matched', 'partial', 'not_found', 'contradictory', 'manual_review')",
            name="screening_criterion_status_allowed",
        ),
        CheckConstraint(
            "weight >= 0 AND weight <= 100", name="screening_criterion_weight_range"
        ),
        CheckConstraint(
            "score >= 0 AND score <= maximum_score",
            name="screening_criterion_score_range",
        ),
        CheckConstraint(
            "maximum_score >= 0 AND maximum_score <= 100",
            name="screening_criterion_maximum_range",
        ),
        CheckConstraint(
            "normalized_score >= 0 AND normalized_score <= 100",
            name="screening_criterion_normalized_range",
        ),
        CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 100",
            name="screening_criterion_confidence_range",
        ),
        CheckConstraint(
            "rule_score IS NULL OR (rule_score >= 0 AND rule_score <= 100)",
            name="screening_criterion_rule_range",
        ),
        CheckConstraint(
            "semantic_score IS NULL OR (semantic_score >= 0 AND semantic_score <= 100)",
            name="screening_criterion_semantic_range",
        ),
        CheckConstraint(
            "llm_score IS NULL OR (llm_score >= 0 AND llm_score <= 100)",
            name="screening_criterion_llm_range",
        ),
        CheckConstraint(
            "rubric_rating IS NULL OR (rubric_rating >= 0 AND rubric_rating <= 5)",
            name="screening_criterion_rubric_rating_range",
        ),
        Index(
            "ix_screening_criterion_organization_run",
            "organization_id",
            "screening_run_id",
        ),
        Index("ix_screening_criterion_requirement", "vacancy_requirement_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    screening_run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("screening_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    vacancy_requirement_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vacancy_requirements.id", ondelete="RESTRICT"),
        nullable=False,
    )
    requirement_type: Mapped[str] = mapped_column(String(64), nullable=False)
    requirement_name: Mapped[str] = mapped_column(Text, nullable=False)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    weight: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    match_status: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    maximum_score: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    normalized_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    rule_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    semantic_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    llm_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    rubric_rating: Mapped[int | None] = mapped_column(SmallInteger)
    score_dimension: Mapped[str] = mapped_column(String(80), nullable=False)
    configured_weight: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    missing_information_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
    )
    evaluation_method: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluation_details_json: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    screening_run: Mapped[ScreeningRun] = relationship(
        back_populates="criterion_results"
    )
    evidence: Mapped[list["ScreeningEvidence"]] = relationship(
        back_populates="criterion_result",
        cascade="all, delete-orphan",
        order_by="ScreeningEvidence.rank",
    )


class ScreeningEvidence(Base):
    __tablename__ = "screening_evidence"
    __table_args__ = (
        UniqueConstraint(
            "criterion_result_id",
            "rank",
            name="uq_screening_evidence_criterion_rank",
        ),
        CheckConstraint("source_page > 0", name="screening_evidence_page_positive"),
        CheckConstraint(
            "end_page IS NULL OR end_page >= source_page",
            name="screening_evidence_page_range_valid",
        ),
        CheckConstraint("rank > 0", name="screening_evidence_rank_positive"),
        CheckConstraint(
            "evidence_strength >= 1 AND evidence_strength <= 3",
            name="screening_evidence_strength_range",
        ),
        CheckConstraint(
            "dense_score IS NULL OR (dense_score >= 0 AND dense_score <= 1)",
            name="screening_evidence_dense_range",
        ),
        CheckConstraint(
            "keyword_score IS NULL OR (keyword_score >= 0 AND keyword_score <= 1)",
            name="screening_evidence_keyword_range",
        ),
        CheckConstraint(
            "retrieval_score >= 0 AND retrieval_score <= 1",
            name="screening_evidence_retrieval_range",
        ),
        CheckConstraint(
            "reranker_score >= 0 AND reranker_score <= 1",
            name="screening_evidence_reranker_range",
        ),
        Index(
            "ix_screening_evidence_organization_result",
            "organization_id",
            "criterion_result_id",
        ),
        Index("ix_screening_evidence_document_chunk", "document_chunk_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    criterion_result_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("screening_criterion_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_chunk_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("document_chunks.id", ondelete="SET NULL"),
    )
    source_page: Mapped[int] = mapped_column(Integer, nullable=False)
    end_page: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str] = mapped_column(String(120), nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(120), nullable=False)
    quoted_text: Mapped[str | None] = mapped_column(Text)
    matched_by_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
    )
    dense_score: Mapped[Decimal | None] = mapped_column(Numeric(7, 6))
    keyword_score: Mapped[Decimal | None] = mapped_column(Numeric(7, 6))
    retrieval_score: Mapped[Decimal] = mapped_column(Numeric(7, 6), nullable=False)
    reranker_score: Mapped[Decimal] = mapped_column(Numeric(7, 6), nullable=False)
    evidence_strength: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    llm_selected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    redacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    criterion_result: Mapped[ScreeningCriterionResult] = relationship(
        back_populates="evidence"
    )
