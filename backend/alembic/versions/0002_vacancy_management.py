"""Add organization-scoped vacancy management tables.

Revision ID: 0002_vacancy_management
Revises: 0001_foundation
Create Date: 2026-07-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0002_vacancy_management"
down_revision: Union[str, Sequence[str], None] = "0001_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "vacancies",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("department", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="draft", nullable=False),
        sa.Column("source_document_id", sa.BigInteger(), nullable=True),
        sa.Column("requirement_schema_version", sa.String(length=64), server_default="vacancy-requirements-v1", nullable=False),
        sa.Column("active_requirement_version", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="vacancy_status_allowed"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_vacancies_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name="fk_vacancies_created_by_users", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_vacancies"),
    )
    op.create_index("ix_vacancies_organization_status", "vacancies", ["organization_id", "status"])
    op.create_index("ix_vacancies_organization_updated_at", "vacancies", ["organization_id", "updated_at"])
    op.create_index("ix_vacancies_created_by", "vacancies", ["created_by"])
    op.create_index("ix_vacancies_source_document_id", "vacancies", ["source_document_id"])

    op.create_table(
        "vacancy_documents",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("vacancy_id", sa.BigInteger(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.String(length=120), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("storage_bucket", sa.String(length=120), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("document_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_vacancy_documents_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["vacancy_id"], ["vacancies.id"],
            name="fk_vacancy_documents_vacancy_id_vacancies", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name="fk_vacancy_documents_created_by_users", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_vacancy_documents"),
        sa.UniqueConstraint("organization_id", "vacancy_id", "file_hash", name="uq_vacancy_documents_hash"),
    )
    op.create_index("ix_vacancy_documents_organization_vacancy", "vacancy_documents", ["organization_id", "vacancy_id"])
    op.create_index("ix_vacancy_documents_created_by", "vacancy_documents", ["created_by"])
    op.create_foreign_key(
        "fk_vacancies_source_document_id_vacancy_documents",
        "vacancies",
        "vacancy_documents",
        ["source_document_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "vacancy_requirement_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("vacancy_id", sa.BigInteger(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default="draft", nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("source_document_id", sa.BigInteger(), nullable=True),
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("extraction_provider", sa.String(length=120), nullable=True),
        sa.Column("extraction_model", sa.String(length=160), nullable=True),
        sa.Column("extraction_prompt_version", sa.String(length=120), nullable=True),
        sa.Column("source_text_hash", sa.String(length=64), nullable=True),
        sa.Column("approved_by", sa.BigInteger(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="vacancy_requirement_version_status_allowed",
        ),
        sa.CheckConstraint("version_number > 0", name="vacancy_requirement_version_positive"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_requirement_versions_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["vacancy_id"], ["vacancies.id"],
            name="fk_requirement_versions_vacancy_id_vacancies", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"], ["users.id"],
            name="fk_requirement_versions_approved_by_users", ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name="fk_requirement_versions_created_by_users", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_vacancy_requirement_versions"),
        sa.UniqueConstraint("vacancy_id", "version_number", name="uq_vacancy_requirement_versions_number"),
    )
    op.create_index("ix_requirement_versions_organization_vacancy", "vacancy_requirement_versions", ["organization_id", "vacancy_id"])
    op.create_index("ix_requirement_versions_vacancy_status", "vacancy_requirement_versions", ["vacancy_id", "status"])
    op.create_index("ix_requirement_versions_source_document_id", "vacancy_requirement_versions", ["source_document_id"])
    op.create_index("ix_requirement_versions_approved_by", "vacancy_requirement_versions", ["approved_by"])
    op.create_index("ix_requirement_versions_created_by", "vacancy_requirement_versions", ["created_by"])
    op.create_foreign_key(
        "fk_requirement_versions_source_document_id_vacancy_documents",
        "vacancy_requirement_versions",
        "vacancy_documents",
        ["source_document_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "vacancy_requirements",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("requirement_type", sa.String(length=64), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("canonical_name", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_required", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("weight", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("minimum_value", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("unit", sa.String(length=64), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("weight >= 0 AND weight <= 100", name="vacancy_requirement_weight_range"),
        sa.CheckConstraint("minimum_value IS NULL OR minimum_value >= 0", name="vacancy_requirement_minimum_nonnegative"),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_vacancy_requirements_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"], ["vacancy_requirement_versions.id"],
            name="fk_vacancy_requirements_version_id_versions", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_vacancy_requirements"),
    )
    op.create_index("ix_vacancy_requirements_organization_version", "vacancy_requirements", ["organization_id", "version_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=True),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("entity_type", sa.String(length=120), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_audit_logs_organization_id_organizations", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"],
            name="fk_audit_logs_actor_user_id_users", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_audit_logs"),
    )
    op.create_index("ix_audit_logs_organization_created_at", "audit_logs", ["organization_id", "created_at"])
    op.create_index("ix_audit_logs_organization_entity", "audit_logs", ["organization_id", "entity_type", "entity_id"])
    op.create_index("ix_audit_logs_actor_user_id", "audit_logs", ["actor_user_id"])


def downgrade() -> None:
    op.drop_index("ix_audit_logs_actor_user_id", table_name="audit_logs")
    op.drop_index("ix_audit_logs_organization_entity", table_name="audit_logs")
    op.drop_index("ix_audit_logs_organization_created_at", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index("ix_vacancy_requirements_organization_version", table_name="vacancy_requirements")
    op.drop_table("vacancy_requirements")

    op.drop_index("ix_requirement_versions_created_by", table_name="vacancy_requirement_versions")
    op.drop_index("ix_requirement_versions_approved_by", table_name="vacancy_requirement_versions")
    op.drop_index("ix_requirement_versions_source_document_id", table_name="vacancy_requirement_versions")
    op.drop_index("ix_requirement_versions_vacancy_status", table_name="vacancy_requirement_versions")
    op.drop_index("ix_requirement_versions_organization_vacancy", table_name="vacancy_requirement_versions")
    op.drop_table("vacancy_requirement_versions")

    op.drop_constraint(
        "fk_vacancies_source_document_id_vacancy_documents",
        "vacancies",
        type_="foreignkey",
    )
    op.drop_index("ix_vacancy_documents_created_by", table_name="vacancy_documents")
    op.drop_index("ix_vacancy_documents_organization_vacancy", table_name="vacancy_documents")
    op.drop_table("vacancy_documents")

    op.drop_index("ix_vacancies_source_document_id", table_name="vacancies")
    op.drop_index("ix_vacancies_created_by", table_name="vacancies")
    op.drop_index("ix_vacancies_organization_updated_at", table_name="vacancies")
    op.drop_index("ix_vacancies_organization_status", table_name="vacancies")
    op.drop_table("vacancies")
