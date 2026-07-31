"""Add candidate and document ingestion tables.

Revision ID: 0003_candidate_ingestion
Revises: 0002_vacancy_management
Create Date: 2026-07-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_candidate_ingestion"
down_revision: Union[str, Sequence[str], None] = "0002_vacancy_management"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "candidates",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'archived')", name="candidate_status_allowed"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_candidates_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name="fk_candidates_created_by_users", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_candidates"),
    )
    op.create_index("ix_candidates_organization_deleted", "candidates", ["organization_id", "deleted_at"])
    op.create_index("ix_candidates_organization_display_name", "candidates", ["organization_id", "display_name"])
    op.create_index("ix_candidates_organization_email", "candidates", ["organization_id", "email"])
    op.create_index("ix_candidates_created_by", "candidates", ["created_by"])

    op.create_table(
        "candidate_documents",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_id", sa.BigInteger(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.String(length=120), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("storage_bucket", sa.String(length=120), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("processing_status", sa.Text(), server_default="uploading", nullable=False),
        sa.Column("processing_generation", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("parser_provider", sa.String(length=120), nullable=True),
        sa.Column("parser_version", sa.String(length=160), nullable=True),
        sa.Column("ocr_used", sa.Boolean(), nullable=True),
        sa.Column("parse_quality_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("upload_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("storage_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "processing_status IN ("
            "'uploading', 'queued', 'processing', 'downloading', 'parsing', "
            "'normalizing', 'extracting', 'chunking', 'embedding', 'indexing', "
            "'ready', 'failed', 'manual_review', 'deleting', 'deleted'"
            ")",
            name="candidate_document_status_allowed",
        ),
        sa.CheckConstraint("file_size > 0", name="candidate_document_file_size_positive"),
        sa.CheckConstraint("document_version > 0", name="candidate_document_version_positive"),
        sa.CheckConstraint(
            "parse_quality_score IS NULL OR (parse_quality_score >= 0 AND parse_quality_score <= 100)",
            name="candidate_document_parse_quality_range",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_candidate_documents_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"], ["candidates.id"],
            name="fk_candidate_documents_candidate_id_candidates", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name="fk_candidate_documents_created_by_users", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_candidate_documents"),
        sa.UniqueConstraint("candidate_id", "document_version", name="uq_candidate_documents_version"),
    )
    op.create_index(
        "ux_candidate_documents_live_hash", "candidate_documents",
        ["organization_id", "candidate_id", "file_hash"], unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_candidate_documents_organization_candidate", "candidate_documents",
        ["organization_id", "candidate_id"],
    )
    op.create_index(
        "ix_candidate_documents_organization_status", "candidate_documents",
        ["organization_id", "processing_status"],
    )
    op.create_index("ix_candidate_documents_created_by", "candidate_documents", ["created_by"])

    op.create_table(
        "document_processing_jobs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("job_type", sa.String(length=120), server_default="process_candidate_document", nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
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
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'completed', 'failed', 'cancelled')",
            name="document_processing_job_status_allowed",
        ),
        sa.CheckConstraint("generation > 0", name="document_processing_job_generation_positive"),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name="document_processing_job_progress_range"),
        sa.CheckConstraint("attempt_count >= 0", name="document_processing_job_attempt_nonnegative"),
        sa.CheckConstraint("max_attempts > 0", name="document_processing_job_max_attempts_positive"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_document_processing_jobs_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["candidate_documents.id"],
            name="fk_document_processing_jobs_document_id_candidate_documents", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name="fk_document_processing_jobs_created_by_users", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_processing_jobs"),
        sa.UniqueConstraint("document_id", "generation", name="uq_document_processing_jobs_generation"),
    )
    op.create_index(
        "ux_document_processing_jobs_active", "document_processing_jobs", ["document_id"],
        unique=True, postgresql_where=sa.text("status IN ('queued', 'processing')"),
    )
    op.create_index(
        "ix_document_processing_jobs_claim", "document_processing_jobs",
        ["status", "available_at", "lease_expires_at"],
    )
    op.create_index(
        "ix_document_processing_jobs_organization_document", "document_processing_jobs",
        ["organization_id", "document_id"],
    )
    op.create_index("ix_document_processing_jobs_created_by", "document_processing_jobs", ["created_by"])

    for table_name in ("candidates", "candidate_documents", "document_processing_jobs"):
        op.execute(sa.text(f'ALTER TABLE "{table_name}" ENABLE ROW LEVEL SECURITY'))


def downgrade() -> None:
    op.drop_index("ix_document_processing_jobs_created_by", table_name="document_processing_jobs")
    op.drop_index("ix_document_processing_jobs_organization_document", table_name="document_processing_jobs")
    op.drop_index("ix_document_processing_jobs_claim", table_name="document_processing_jobs")
    op.drop_index("ux_document_processing_jobs_active", table_name="document_processing_jobs")
    op.drop_table("document_processing_jobs")

    op.drop_index("ix_candidate_documents_created_by", table_name="candidate_documents")
    op.drop_index("ix_candidate_documents_organization_status", table_name="candidate_documents")
    op.drop_index("ix_candidate_documents_organization_candidate", table_name="candidate_documents")
    op.drop_index("ux_candidate_documents_live_hash", table_name="candidate_documents")
    op.drop_table("candidate_documents")

    op.drop_index("ix_candidates_created_by", table_name="candidates")
    op.drop_index("ix_candidates_organization_email", table_name="candidates")
    op.drop_index("ix_candidates_organization_display_name", table_name="candidates")
    op.drop_index("ix_candidates_organization_deleted", table_name="candidates")
    op.drop_table("candidates")
