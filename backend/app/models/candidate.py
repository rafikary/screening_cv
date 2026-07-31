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
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Candidate(TimestampMixin, Base):
    __tablename__ = "candidates"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'archived')", name="candidate_status_allowed"),
        Index("ix_candidates_organization_deleted", "organization_id", "deleted_at"),
        Index("ix_candidates_organization_display_name", "organization_id", "display_name"),
        Index("ix_candidates_organization_email", "organization_id", "email"),
        Index("ix_candidates_created_by", "created_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active", server_default="active")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    documents: Mapped[list["CandidateDocument"]] = relationship(
        back_populates="candidate",
        order_by="CandidateDocument.document_version",
    )


class CandidateDocument(TimestampMixin, Base):
    __tablename__ = "candidate_documents"
    __table_args__ = (
        CheckConstraint(
            "processing_status IN ("
            "'uploading', 'queued', 'processing', 'downloading', 'parsing', "
            "'normalizing', 'extracting', 'chunking', 'embedding', 'indexing', "
            "'ready', 'failed', 'manual_review', 'deleting', 'deleted'"
            ")",
            name="candidate_document_status_allowed",
        ),
        CheckConstraint("file_size > 0", name="candidate_document_file_size_positive"),
        CheckConstraint("document_version > 0", name="candidate_document_version_positive"),
        CheckConstraint(
            "parse_quality_score IS NULL OR (parse_quality_score >= 0 AND parse_quality_score <= 100)",
            name="candidate_document_parse_quality_range",
        ),
        UniqueConstraint("candidate_id", "document_version", name="uq_candidate_documents_version"),
        Index(
            "ux_candidate_documents_live_hash",
            "organization_id",
            "candidate_id",
            "file_hash",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_candidate_documents_organization_candidate", "organization_id", "candidate_id"),
        Index("ix_candidate_documents_organization_status", "organization_id", "processing_status"),
        Index("ix_candidate_documents_created_by", "created_by"),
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
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_bucket: Mapped[str] = mapped_column(String(120), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    document_version: Mapped[int] = mapped_column(Integer, nullable=False)
    processing_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="uploading",
        server_default="uploading",
    )
    processing_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_message: Mapped[str | None] = mapped_column(Text)
    parser_provider: Mapped[str | None] = mapped_column(String(120))
    parser_version: Mapped[str | None] = mapped_column(String(160))
    ocr_used: Mapped[bool | None] = mapped_column(Boolean)
    parse_quality_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    upload_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    storage_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))

    candidate: Mapped["Candidate"] = relationship(back_populates="documents")
    processing_jobs: Mapped[list["DocumentProcessingJob"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentProcessingJob.generation",
    )


class DocumentProcessingJob(TimestampMixin, Base):
    __tablename__ = "document_processing_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'processing', 'completed', 'manual_review', 'failed', 'cancelled')",
            name="document_processing_job_status_allowed",
        ),
        CheckConstraint("generation > 0", name="document_processing_job_generation_positive"),
        CheckConstraint("progress >= 0 AND progress <= 100", name="document_processing_job_progress_range"),
        CheckConstraint("attempt_count >= 0", name="document_processing_job_attempt_nonnegative"),
        CheckConstraint("max_attempts > 0", name="document_processing_job_max_attempts_positive"),
        UniqueConstraint("document_id", "generation", name="uq_document_processing_jobs_generation"),
        Index(
            "ux_document_processing_jobs_active",
            "document_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
        Index(
            "ix_document_processing_jobs_claim",
            "status",
            "available_at",
            "lease_expires_at",
        ),
        Index("ix_document_processing_jobs_organization_document", "organization_id", "document_id"),
        Index("ix_document_processing_jobs_created_by", "created_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_type: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        default="process_candidate_document",
        server_default="process_candidate_document",
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued", server_default="queued")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default="3")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    locked_by: Mapped[str | None] = mapped_column(String(160))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))

    document: Mapped["CandidateDocument"] = relationship(back_populates="processing_jobs")
