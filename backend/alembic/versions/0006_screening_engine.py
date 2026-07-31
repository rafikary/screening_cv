"""Add durable immutable screening engine records.

Revision ID: 0006_screening_engine
Revises: 0005_chunking_embeddings_indexing
Create Date: 2026-07-31
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_screening_engine"
down_revision: str | Sequence[str] | None = "0005_chunking_embeddings_indexing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "screening_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("vacancy_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_document_id", sa.BigInteger(), nullable=False),
        sa.Column("requirement_version_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=True),
        sa.Column("document_index_id", sa.BigInteger(), nullable=True),
        sa.Column("retry_of_run_id", sa.BigInteger(), nullable=True),
        sa.Column("document_generation", sa.Integer(), nullable=False),
        sa.Column("index_version", sa.Integer(), nullable=False),
        sa.Column("requirement_version_number", sa.Integer(), nullable=False),
        sa.Column("evidence_top_k", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.String(length=160), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("final_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("confidence_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("confidence_level", sa.String(length=64), nullable=True),
        sa.Column("recommendation", sa.String(length=64), nullable=True),
        sa.Column("scoring_version", sa.String(length=64), nullable=False),
        sa.Column("rule_version", sa.String(length=64), nullable=False),
        sa.Column("semantic_version", sa.String(length=64), nullable=False),
        sa.Column("confidence_version", sa.String(length=64), nullable=False),
        sa.Column("retrieval_version", sa.String(length=64), nullable=False),
        sa.Column("query_version", sa.String(length=64), nullable=False),
        sa.Column("reranker_version", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("embedding_provider", sa.String(length=120), nullable=False),
        sa.Column("embedding_model", sa.String(length=200), nullable=False),
        sa.Column("evaluator_provider", sa.String(length=120), nullable=False),
        sa.Column("evaluator_model", sa.String(length=200), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'completed', 'manual_review', 'failed', 'cancelled')",
            name="screening_run_status_allowed",
        ),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name="screening_run_progress_range"),
        sa.CheckConstraint("attempt_count >= 0", name="screening_run_attempt_nonnegative"),
        sa.CheckConstraint("max_attempts > 0", name="screening_run_max_attempts_positive"),
        sa.CheckConstraint("document_generation > 0", name="screening_run_generation_positive"),
        sa.CheckConstraint("index_version > 0", name="screening_run_index_version_positive"),
        sa.CheckConstraint(
            "requirement_version_number > 0",
            name="screening_run_requirement_version_positive",
        ),
        sa.CheckConstraint("evidence_top_k > 0", name="screening_run_evidence_top_k_positive"),
        sa.CheckConstraint(
            "final_score IS NULL OR (final_score >= 0 AND final_score <= 100)",
            name="screening_run_final_score_range",
        ),
        sa.CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 100)",
            name="screening_run_confidence_range",
        ),
        sa.CheckConstraint(
            "recommendation IS NULL OR recommendation IN "
            "('strong_match', 'good_match', 'possible_match', 'low_match', 'manual_review')",
            name="screening_run_recommendation_allowed",
        ),
        sa.CheckConstraint(
            "confidence_level IS NULL OR confidence_level IN "
            "('high', 'medium', 'low', 'manual_review_required')",
            name="screening_run_confidence_level_allowed",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["vacancy_id"], ["vacancies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["candidate_document_id"], ["candidate_documents.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["requirement_version_id"],
            ["vacancy_requirement_versions.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_profile_id"], ["candidate_profiles.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["document_index_id"], ["document_indexes.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["retry_of_run_id"], ["screening_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ux_screening_runs_active_candidate",
        "screening_runs",
        ["vacancy_id", "candidate_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'processing')"),
    )
    op.create_index(
        "ix_screening_runs_claim",
        "screening_runs",
        ["status", "available_at", "lease_expires_at"],
    )
    op.create_index(
        "ix_screening_runs_organization_vacancy",
        "screening_runs",
        ["organization_id", "vacancy_id"],
    )
    op.create_index(
        "ix_screening_runs_organization_candidate",
        "screening_runs",
        ["organization_id", "candidate_id"],
    )
    op.create_index(
        "ix_screening_runs_ranking",
        "screening_runs",
        [
            "organization_id",
            "vacancy_id",
            "requirement_version_id",
            "scoring_version",
            "completed_at",
        ],
    )
    op.create_index("ix_screening_runs_retry_of", "screening_runs", ["retry_of_run_id"])

    op.create_table(
        "screening_criterion_results",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("screening_run_id", sa.BigInteger(), nullable=False),
        sa.Column("vacancy_requirement_id", sa.BigInteger(), nullable=False),
        sa.Column("requirement_type", sa.String(length=64), nullable=False),
        sa.Column("requirement_name", sa.Text(), nullable=False),
        sa.Column("is_required", sa.Boolean(), nullable=False),
        sa.Column("weight", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("match_status", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("maximum_score", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("normalized_score", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("confidence_score", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("rule_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("semantic_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("llm_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("evaluation_method", sa.String(length=64), nullable=False),
        sa.Column(
            "evaluation_details_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "match_status IN ('matched', 'partial', 'not_found', 'contradictory', 'manual_review')",
            name="screening_criterion_status_allowed",
        ),
        sa.CheckConstraint("weight >= 0 AND weight <= 100", name="screening_criterion_weight_range"),
        sa.CheckConstraint("score >= 0 AND score <= maximum_score", name="screening_criterion_score_range"),
        sa.CheckConstraint(
            "maximum_score >= 0 AND maximum_score <= 100",
            name="screening_criterion_maximum_range",
        ),
        sa.CheckConstraint(
            "normalized_score >= 0 AND normalized_score <= 100",
            name="screening_criterion_normalized_range",
        ),
        sa.CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 100",
            name="screening_criterion_confidence_range",
        ),
        sa.CheckConstraint(
            "rule_score IS NULL OR (rule_score >= 0 AND rule_score <= 100)",
            name="screening_criterion_rule_range",
        ),
        sa.CheckConstraint(
            "semantic_score IS NULL OR (semantic_score >= 0 AND semantic_score <= 100)",
            name="screening_criterion_semantic_range",
        ),
        sa.CheckConstraint(
            "llm_score IS NULL OR (llm_score >= 0 AND llm_score <= 100)",
            name="screening_criterion_llm_range",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["screening_run_id"], ["screening_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["vacancy_requirement_id"], ["vacancy_requirements.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "screening_run_id",
            "vacancy_requirement_id",
            name="uq_screening_criterion_run_requirement",
        ),
    )
    op.create_index(
        "ix_screening_criterion_organization_run",
        "screening_criterion_results",
        ["organization_id", "screening_run_id"],
    )
    op.create_index(
        "ix_screening_criterion_requirement",
        "screening_criterion_results",
        ["vacancy_requirement_id"],
    )

    op.create_table(
        "screening_evidence",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_result_id", sa.BigInteger(), nullable=False),
        sa.Column("document_chunk_id", sa.BigInteger(), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=False),
        sa.Column("end_page", sa.Integer(), nullable=True),
        sa.Column("section", sa.String(length=120), nullable=False),
        sa.Column("quoted_text", sa.Text(), nullable=True),
        sa.Column(
            "matched_by_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("dense_score", sa.Numeric(precision=7, scale=6), nullable=True),
        sa.Column("keyword_score", sa.Numeric(precision=7, scale=6), nullable=True),
        sa.Column("retrieval_score", sa.Numeric(precision=7, scale=6), nullable=False),
        sa.Column("reranker_score", sa.Numeric(precision=7, scale=6), nullable=False),
        sa.Column("evidence_strength", sa.SmallInteger(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("llm_selected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("redacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("source_page > 0", name="screening_evidence_page_positive"),
        sa.CheckConstraint(
            "end_page IS NULL OR end_page >= source_page",
            name="screening_evidence_page_range_valid",
        ),
        sa.CheckConstraint("rank > 0", name="screening_evidence_rank_positive"),
        sa.CheckConstraint(
            "evidence_strength >= 1 AND evidence_strength <= 3",
            name="screening_evidence_strength_range",
        ),
        sa.CheckConstraint(
            "dense_score IS NULL OR (dense_score >= 0 AND dense_score <= 1)",
            name="screening_evidence_dense_range",
        ),
        sa.CheckConstraint(
            "keyword_score IS NULL OR (keyword_score >= 0 AND keyword_score <= 1)",
            name="screening_evidence_keyword_range",
        ),
        sa.CheckConstraint(
            "retrieval_score >= 0 AND retrieval_score <= 1",
            name="screening_evidence_retrieval_range",
        ),
        sa.CheckConstraint(
            "reranker_score >= 0 AND reranker_score <= 1",
            name="screening_evidence_reranker_range",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["criterion_result_id"],
            ["screening_criterion_results.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_chunk_id"], ["document_chunks.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "criterion_result_id",
            "rank",
            name="uq_screening_evidence_criterion_rank",
        ),
    )
    op.create_index(
        "ix_screening_evidence_organization_result",
        "screening_evidence",
        ["organization_id", "criterion_result_id"],
    )
    op.create_index(
        "ix_screening_evidence_document_chunk",
        "screening_evidence",
        ["document_chunk_id"],
    )

    for table_name in (
        "screening_runs",
        "screening_criterion_results",
        "screening_evidence",
    ):
        op.execute(sa.text(f'ALTER TABLE "{table_name}" ENABLE ROW LEVEL SECURITY'))


def downgrade() -> None:
    op.drop_index("ix_screening_evidence_document_chunk", table_name="screening_evidence")
    op.drop_index("ix_screening_evidence_organization_result", table_name="screening_evidence")
    op.drop_table("screening_evidence")

    op.drop_index("ix_screening_criterion_requirement", table_name="screening_criterion_results")
    op.drop_index("ix_screening_criterion_organization_run", table_name="screening_criterion_results")
    op.drop_table("screening_criterion_results")

    op.drop_index("ix_screening_runs_retry_of", table_name="screening_runs")
    op.drop_index("ix_screening_runs_ranking", table_name="screening_runs")
    op.drop_index("ix_screening_runs_organization_candidate", table_name="screening_runs")
    op.drop_index("ix_screening_runs_organization_vacancy", table_name="screening_runs")
    op.drop_index("ix_screening_runs_claim", table_name="screening_runs")
    op.drop_index("ux_screening_runs_active_candidate", table_name="screening_runs")
    op.drop_table("screening_runs")
