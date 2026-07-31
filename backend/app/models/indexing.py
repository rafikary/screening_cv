from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class DocumentIndex(TimestampMixin, Base):
    __tablename__ = "document_indexes"
    __table_args__ = (
        CheckConstraint("generation > 0", name="document_index_generation_positive"),
        CheckConstraint("index_version > 0", name="document_index_version_positive"),
        CheckConstraint(
            "status IN ('building', 'active', 'superseded', 'failed')",
            name="document_index_status_allowed",
        ),
        CheckConstraint("expected_chunk_count >= 0", name="document_index_expected_count_nonnegative"),
        CheckConstraint("indexed_chunk_count >= 0", name="document_index_indexed_count_nonnegative"),
        CheckConstraint(
            "indexed_chunk_count <= expected_chunk_count",
            name="document_index_indexed_not_over_expected",
        ),
        CheckConstraint(
            "embedding_dimension IS NULL OR embedding_dimension > 0",
            name="document_index_dimension_positive",
        ),
        UniqueConstraint("document_id", "index_version", name="uq_document_indexes_version"),
        Index(
            "ux_document_indexes_active",
            "document_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_document_indexes_organization_document", "organization_id", "document_id"),
        Index("ix_document_indexes_document_generation", "document_id", "generation"),
        Index("ix_document_indexes_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidates.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    parsed_document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("parsed_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    candidate_profile_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    index_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="building", server_default="building")
    indexing_version: Mapped[str] = mapped_column(String(64), nullable=False)
    chunking_version: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(120), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer)
    vector_store_provider: Mapped[str] = mapped_column(String(120), nullable=False)
    collection_name: Mapped[str] = mapped_column(String(160), nullable=False)
    expected_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    indexed_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_message: Mapped[str | None] = mapped_column(Text)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))

    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document_index",
        cascade="all, delete-orphan",
        order_by="DocumentChunk.chunk_index",
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        CheckConstraint("generation > 0", name="document_chunk_generation_positive"),
        CheckConstraint("chunk_index >= 0", name="document_chunk_index_nonnegative"),
        CheckConstraint("page_number > 0", name="document_chunk_page_positive"),
        CheckConstraint(
            "end_page_number IS NULL OR end_page_number >= page_number",
            name="document_chunk_page_range_valid",
        ),
        UniqueConstraint("document_index_id", "chunk_index", name="uq_document_chunks_index_position"),
        UniqueConstraint("vector_store_id", name="uq_document_chunks_vector_store_id"),
        Index("ix_document_chunks_organization_candidate", "organization_id", "candidate_id"),
        Index("ix_document_chunks_organization_document", "organization_id", "document_id"),
        Index("ix_document_chunks_document_generation", "document_id", "generation"),
        Index("ix_document_chunks_document_index", "document_index_id"),
        Index("ix_document_chunks_content_hash", "content_hash"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidates.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_index_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("document_indexes.id", ondelete="CASCADE"),
        nullable=False,
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_type: Mapped[str] = mapped_column(String(120), nullable=False)
    section: Mapped[str] = mapped_column(String(120), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    end_page_number: Mapped[int | None] = mapped_column(Integer)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunking_version: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(120), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    vector_store_id: Mapped[str | None] = mapped_column(String(240))
    metadata_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    document_index: Mapped[DocumentIndex] = relationship(back_populates="chunks")
