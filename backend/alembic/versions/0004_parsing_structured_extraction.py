"""Add parsing and structured candidate profile tables.

Revision ID: 0004_parsing_structured_extraction
Revises: 0003_candidate_ingestion
Create Date: 2026-07-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0004_parsing_structured_extraction"
down_revision: Union[str, Sequence[str], None] = "0003_candidate_ingestion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Later revisions exceed Alembic's default VARCHAR(32) version column.
    op.alter_column(
        "alembic_version",
        "version_num",
        existing_type=sa.String(length=32),
        type_=sa.String(length=64),
    )

    op.drop_constraint(
        op.f("ck_document_processing_jobs_document_processing_job_status_allowed"),
        "document_processing_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "document_processing_job_status_allowed",
        "document_processing_jobs",
        "status IN ('queued', 'processing', 'completed', 'manual_review', 'failed', 'cancelled')",
    )

    op.create_table(
        "parsed_documents",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("pages_json", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("sections_json", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("parse_metadata_json", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("quality_signals_json", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("parse_quality_score", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("quality_version", sa.String(length=64), nullable=False),
        sa.Column("parser_provider", sa.String(length=120), nullable=False),
        sa.Column("parser_version", sa.String(length=160), nullable=False),
        sa.Column("provider_job_id", sa.String(length=200), nullable=True),
        sa.Column("raw_parse_storage_bucket", sa.String(length=120), nullable=True),
        sa.Column("raw_parse_storage_path", sa.Text(), nullable=True),
        sa.Column("ocr_used", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("generation > 0", name="parsed_document_generation_positive"),
        sa.CheckConstraint(
            "parse_quality_score >= 0 AND parse_quality_score <= 100",
            name="parsed_document_quality_range",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_parsed_documents_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["candidate_documents.id"],
            name="fk_parsed_documents_document_id_candidate_documents", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_parsed_documents"),
        sa.UniqueConstraint("document_id", "generation", name="uq_parsed_documents_generation"),
    )
    op.create_index(
        "ix_parsed_documents_organization_document",
        "parsed_documents",
        ["organization_id", "document_id"],
    )
    op.create_index(
        "ix_parsed_documents_document_generation",
        "parsed_documents",
        ["document_id", "generation"],
    )

    op.create_table(
        "candidate_profiles",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_id", sa.BigInteger(), nullable=False),
        sa.Column("source_document_id", sa.BigInteger(), nullable=False),
        sa.Column("parsed_document_id", sa.BigInteger(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("total_experience_months", sa.Integer(), nullable=True),
        sa.Column("education_level", sa.String(length=120), nullable=True),
        sa.Column("profile_schema_version", sa.String(length=64), nullable=False),
        sa.Column("extraction_provider", sa.String(length=120), nullable=False),
        sa.Column("extraction_model", sa.String(length=160), nullable=False),
        sa.Column("extraction_prompt_version", sa.String(length=120), nullable=False),
        sa.Column("extraction_quality_score", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column(
            "manual_review_reasons_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("generation > 0", name="candidate_profile_generation_positive"),
        sa.CheckConstraint(
            "total_experience_months IS NULL OR total_experience_months >= 0",
            name="candidate_profile_experience_nonnegative",
        ),
        sa.CheckConstraint(
            "extraction_quality_score >= 0 AND extraction_quality_score <= 100",
            name="candidate_profile_quality_range",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_candidate_profiles_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"], ["candidates.id"],
            name="fk_candidate_profiles_candidate_id_candidates", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_document_id"], ["candidate_documents.id"],
            name="fk_candidate_profiles_source_document_id_candidate_documents", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parsed_document_id"], ["parsed_documents.id"],
            name="fk_candidate_profiles_parsed_document_id_parsed_documents", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_candidate_profiles"),
        sa.UniqueConstraint("parsed_document_id", name="uq_candidate_profiles_parsed_document_id"),
        sa.UniqueConstraint("source_document_id", "generation", name="uq_candidate_profiles_generation"),
    )
    op.create_index(
        "ix_candidate_profiles_organization_candidate",
        "candidate_profiles",
        ["organization_id", "candidate_id"],
    )
    op.create_index(
        "ix_candidate_profiles_document_generation",
        "candidate_profiles",
        ["source_document_id", "generation"],
    )

    op.create_table(
        "candidate_experiences",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=False),
        sa.Column("company", sa.Text(), nullable=True),
        sa.Column("position", sa.Text(), nullable=True),
        sa.Column("start_date", sa.String(length=7), nullable=True),
        sa.Column("end_date", sa.String(length=7), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("dates_ambiguous", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("source_page > 0", name="candidate_experience_source_page_positive"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_candidate_experiences_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_profile_id"], ["candidate_profiles.id"],
            name="fk_candidate_experiences_profile", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_candidate_experiences"),
    )
    op.create_index(
        "ix_candidate_experiences_organization_profile",
        "candidate_experiences",
        ["organization_id", "candidate_profile_id"],
    )

    op.create_table(
        "candidate_skills",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("canonical_name", sa.Text(), nullable=False),
        sa.Column("evidence_level", sa.SmallInteger(), nullable=False),
        sa.Column("experience_months", sa.Integer(), nullable=True),
        sa.Column("source_section", sa.String(length=120), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "evidence_level >= 1 AND evidence_level <= 4",
            name="candidate_skill_evidence_range",
        ),
        sa.CheckConstraint(
            "experience_months IS NULL OR experience_months >= 0",
            name="candidate_skill_experience_nonnegative",
        ),
        sa.CheckConstraint("source_page > 0", name="candidate_skill_source_page_positive"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_candidate_skills_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_profile_id"], ["candidate_profiles.id"],
            name="fk_candidate_skills_profile", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_candidate_skills"),
    )
    op.create_index(
        "ix_candidate_skills_organization_profile",
        "candidate_skills",
        ["organization_id", "candidate_profile_id"],
    )
    op.create_index("ix_candidate_skills_canonical_name", "candidate_skills", ["canonical_name"])

    for table_name in (
        "parsed_documents",
        "candidate_profiles",
        "candidate_experiences",
        "candidate_skills",
    ):
        op.execute(sa.text(f'ALTER TABLE "{table_name}" ENABLE ROW LEVEL SECURITY'))


def downgrade() -> None:
    op.drop_index("ix_candidate_skills_canonical_name", table_name="candidate_skills")
    op.drop_index("ix_candidate_skills_organization_profile", table_name="candidate_skills")
    op.drop_table("candidate_skills")

    op.drop_index("ix_candidate_experiences_organization_profile", table_name="candidate_experiences")
    op.drop_table("candidate_experiences")

    op.drop_index("ix_candidate_profiles_document_generation", table_name="candidate_profiles")
    op.drop_index("ix_candidate_profiles_organization_candidate", table_name="candidate_profiles")
    op.drop_table("candidate_profiles")

    op.drop_index("ix_parsed_documents_document_generation", table_name="parsed_documents")
    op.drop_index("ix_parsed_documents_organization_document", table_name="parsed_documents")
    op.drop_table("parsed_documents")

    op.drop_constraint(
        op.f("ck_document_processing_jobs_document_processing_job_status_allowed"),
        "document_processing_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "document_processing_job_status_allowed",
        "document_processing_jobs",
        "status IN ('queued', 'processing', 'completed', 'failed', 'cancelled')",
    )
