"""Add versioned document chunks and vector index metadata.

Revision ID: 0005_chunking_embeddings_indexing
Revises: 0004_parsing_structured_extraction
Create Date: 2026-07-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005_chunking_embeddings_indexing"
down_revision: str | Sequence[str] | None = "0004_parsing_structured_extraction"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_indexes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_id", sa.BigInteger(), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("parsed_document_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("index_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default="building", nullable=False),
        sa.Column("indexing_version", sa.String(length=64), nullable=False),
        sa.Column("chunking_version", sa.String(length=64), nullable=False),
        sa.Column("embedding_provider", sa.String(length=120), nullable=False),
        sa.Column("embedding_model", sa.String(length=200), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), nullable=True),
        sa.Column("vector_store_provider", sa.String(length=120), nullable=False),
        sa.Column("collection_name", sa.String(length=160), nullable=False),
        sa.Column("expected_chunk_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("indexed_chunk_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("generation > 0", name="document_index_generation_positive"),
        sa.CheckConstraint("index_version > 0", name="document_index_version_positive"),
        sa.CheckConstraint(
            "status IN ('building', 'active', 'superseded', 'failed')",
            name="document_index_status_allowed",
        ),
        sa.CheckConstraint(
            "expected_chunk_count >= 0",
            name="document_index_expected_count_nonnegative",
        ),
        sa.CheckConstraint(
            "indexed_chunk_count >= 0",
            name="document_index_indexed_count_nonnegative",
        ),
        sa.CheckConstraint(
            "indexed_chunk_count <= expected_chunk_count",
            name="document_index_indexed_not_over_expected",
        ),
        sa.CheckConstraint(
            "embedding_dimension IS NULL OR embedding_dimension > 0",
            name="document_index_dimension_positive",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_document_indexes_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["candidates.id"],
            name="fk_document_indexes_candidate_id_candidates",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["candidate_documents.id"],
            name="fk_document_indexes_document_id_candidate_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parsed_document_id"],
            ["parsed_documents.id"],
            name="fk_document_indexes_parsed_document_id_parsed_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_profile_id"],
            ["candidate_profiles.id"],
            name="fk_document_indexes_candidate_profile_id_candidate_profiles",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_document_indexes_created_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_indexes"),
        sa.UniqueConstraint("document_id", "index_version", name="uq_document_indexes_version"),
    )
    op.create_index(
        "ux_document_indexes_active",
        "document_indexes",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_document_indexes_organization_document",
        "document_indexes",
        ["organization_id", "document_id"],
    )
    op.create_index(
        "ix_document_indexes_document_generation",
        "document_indexes",
        ["document_id", "generation"],
    )
    op.create_index("ix_document_indexes_status", "document_indexes", ["status"])

    op.create_table(
        "document_chunks",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_id", sa.BigInteger(), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("document_index_id", sa.BigInteger(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("chunk_type", sa.String(length=120), nullable=False),
        sa.Column("section", sa.String(length=120), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("end_page_number", sa.Integer(), nullable=True),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("chunking_version", sa.String(length=64), nullable=False),
        sa.Column("embedding_provider", sa.String(length=120), nullable=False),
        sa.Column("embedding_model", sa.String(length=200), nullable=False),
        sa.Column("vector_store_id", sa.String(length=240), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("generation > 0", name="document_chunk_generation_positive"),
        sa.CheckConstraint("chunk_index >= 0", name="document_chunk_index_nonnegative"),
        sa.CheckConstraint("page_number > 0", name="document_chunk_page_positive"),
        sa.CheckConstraint(
            "end_page_number IS NULL OR end_page_number >= page_number",
            name="document_chunk_page_range_valid",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_document_chunks_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["candidates.id"],
            name="fk_document_chunks_candidate_id_candidates",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["candidate_documents.id"],
            name="fk_document_chunks_document_id_candidate_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_index_id"],
            ["document_indexes.id"],
            name="fk_document_chunks_document_index_id_document_indexes",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_chunks"),
        sa.UniqueConstraint(
            "document_index_id",
            "chunk_index",
            name="uq_document_chunks_index_position",
        ),
        sa.UniqueConstraint("vector_store_id", name="uq_document_chunks_vector_store_id"),
    )
    op.create_index(
        "ix_document_chunks_organization_candidate",
        "document_chunks",
        ["organization_id", "candidate_id"],
    )
    op.create_index(
        "ix_document_chunks_organization_document",
        "document_chunks",
        ["organization_id", "document_id"],
    )
    op.create_index(
        "ix_document_chunks_document_generation",
        "document_chunks",
        ["document_id", "generation"],
    )
    op.create_index("ix_document_chunks_document_index", "document_chunks", ["document_index_id"])
    op.create_index("ix_document_chunks_content_hash", "document_chunks", ["content_hash"])

    for table_name in ("document_indexes", "document_chunks"):
        op.execute(sa.text(f'ALTER TABLE "{table_name}" ENABLE ROW LEVEL SECURITY'))


def downgrade() -> None:
    op.drop_index("ix_document_chunks_content_hash", table_name="document_chunks")
    op.drop_index("ix_document_chunks_document_index", table_name="document_chunks")
    op.drop_index("ix_document_chunks_document_generation", table_name="document_chunks")
    op.drop_index("ix_document_chunks_organization_document", table_name="document_chunks")
    op.drop_index("ix_document_chunks_organization_candidate", table_name="document_chunks")
    op.drop_table("document_chunks")

    op.drop_index("ix_document_indexes_status", table_name="document_indexes")
    op.drop_index("ix_document_indexes_document_generation", table_name="document_indexes")
    op.drop_index("ix_document_indexes_organization_document", table_name="document_indexes")
    op.drop_index("ux_document_indexes_active", table_name="document_indexes")
    op.drop_table("document_indexes")
