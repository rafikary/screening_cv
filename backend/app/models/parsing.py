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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class ParsedDocument(Base):
    __tablename__ = "parsed_documents"
    __table_args__ = (
        UniqueConstraint("document_id", "generation", name="uq_parsed_documents_generation"),
        CheckConstraint("generation > 0", name="parsed_document_generation_positive"),
        CheckConstraint(
            "parse_quality_score >= 0 AND parse_quality_score <= 100",
            name="parsed_document_quality_range",
        ),
        Index("ix_parsed_documents_organization_document", "organization_id", "document_id"),
        Index("ix_parsed_documents_document_generation", "document_id", "generation"),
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
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    pages_json: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    sections_json: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    parse_metadata_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    quality_signals_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    parse_quality_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    quality_version: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_provider: Mapped[str] = mapped_column(String(120), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(160), nullable=False)
    provider_job_id: Mapped[str | None] = mapped_column(String(200))
    raw_parse_storage_bucket: Mapped[str | None] = mapped_column(String(120))
    raw_parse_storage_path: Mapped[str | None] = mapped_column(Text)
    ocr_used: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    profile: Mapped["CandidateProfile | None"] = relationship(back_populates="parsed_document")


class CandidateProfile(TimestampMixin, Base):
    __tablename__ = "candidate_profiles"
    __table_args__ = (
        UniqueConstraint("source_document_id", "generation", name="uq_candidate_profiles_generation"),
        CheckConstraint("generation > 0", name="candidate_profile_generation_positive"),
        CheckConstraint(
            "total_experience_months IS NULL OR total_experience_months >= 0",
            name="candidate_profile_experience_nonnegative",
        ),
        CheckConstraint(
            "extraction_quality_score >= 0 AND extraction_quality_score <= 100",
            name="candidate_profile_quality_range",
        ),
        Index("ix_candidate_profiles_organization_candidate", "organization_id", "candidate_id"),
        Index("ix_candidate_profiles_document_generation", "source_document_id", "generation"),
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
    source_document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    parsed_document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("parsed_documents.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    total_experience_months: Mapped[int | None] = mapped_column(Integer)
    education_level: Mapped[str | None] = mapped_column(String(120))
    profile_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_provider: Mapped[str] = mapped_column(String(120), nullable=False)
    extraction_model: Mapped[str] = mapped_column(String(160), nullable=False)
    extraction_prompt_version: Mapped[str] = mapped_column(String(120), nullable=False)
    extraction_quality_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    manual_review_reasons_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
    )

    parsed_document: Mapped[ParsedDocument] = relationship(back_populates="profile")
    experiences: Mapped[list["CandidateExperience"]] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="CandidateExperience.id",
    )
    skills: Mapped[list["CandidateSkill"]] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="CandidateSkill.id",
    )


class CandidateExperience(Base):
    __tablename__ = "candidate_experiences"
    __table_args__ = (
        CheckConstraint("source_page > 0", name="candidate_experience_source_page_positive"),
        Index("ix_candidate_experiences_organization_profile", "organization_id", "candidate_profile_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_profile_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    company: Mapped[str | None] = mapped_column(Text)
    position: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[str | None] = mapped_column(String(7))
    end_date: Mapped[str | None] = mapped_column(String(7))
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    dates_ambiguous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    description: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[int] = mapped_column(Integer, nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    profile: Mapped[CandidateProfile] = relationship(back_populates="experiences")


class CandidateSkill(Base):
    __tablename__ = "candidate_skills"
    __table_args__ = (
        CheckConstraint("evidence_level >= 1 AND evidence_level <= 4", name="candidate_skill_evidence_range"),
        CheckConstraint(
            "experience_months IS NULL OR experience_months >= 0",
            name="candidate_skill_experience_nonnegative",
        ),
        CheckConstraint("source_page > 0", name="candidate_skill_source_page_positive"),
        Index("ix_candidate_skills_organization_profile", "organization_id", "candidate_profile_id"),
        Index("ix_candidate_skills_canonical_name", "canonical_name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_profile_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    experience_months: Mapped[int | None] = mapped_column(Integer)
    source_section: Mapped[str | None] = mapped_column(String(120))
    source_page: Mapped[int] = mapped_column(Integer, nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    profile: Mapped[CandidateProfile] = relationship(back_populates="skills")
