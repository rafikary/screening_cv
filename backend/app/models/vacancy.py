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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Vacancy(TimestampMixin, Base):
    __tablename__ = "vacancies"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="vacancy_status_allowed",
        ),
        Index("ix_vacancies_organization_status", "organization_id", "status"),
        Index("ix_vacancies_organization_updated_at", "organization_id", "updated_at"),
        Index("ix_vacancies_created_by", "created_by"),
        Index("ix_vacancies_source_document_id", "source_document_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    department: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="draft", server_default="draft"
    )
    source_document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("vacancy_documents.id", ondelete="SET NULL")
    )
    requirement_schema_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="vacancy-requirements-v1",
        server_default="vacancy-requirements-v1",
    )
    active_requirement_version: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )

    documents: Mapped[list["VacancyDocument"]] = relationship(
        back_populates="vacancy", foreign_keys="VacancyDocument.vacancy_id"
    )
    requirement_versions: Mapped[list["VacancyRequirementVersion"]] = relationship(
        back_populates="vacancy", order_by="VacancyRequirementVersion.version_number"
    )


class VacancyDocument(TimestampMixin, Base):
    __tablename__ = "vacancy_documents"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "vacancy_id",
            "file_hash",
            name="uq_vacancy_documents_hash",
        ),
        Index(
            "ix_vacancy_documents_organization_vacancy", "organization_id", "vacancy_id"
        ),
        Index("ix_vacancy_documents_created_by", "created_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    vacancy_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vacancies.id", ondelete="CASCADE"),
        nullable=False,
    )
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_bucket: Mapped[str] = mapped_column(String(120), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    document_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )

    vacancy: Mapped["Vacancy"] = relationship(
        back_populates="documents", foreign_keys=[vacancy_id]
    )


class VacancyRequirementVersion(TimestampMixin, Base):
    __tablename__ = "vacancy_requirement_versions"
    __table_args__ = (
        UniqueConstraint(
            "vacancy_id",
            "version_number",
            name="uq_vacancy_requirement_versions_number",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="vacancy_requirement_version_status_allowed",
        ),
        CheckConstraint(
            "version_number > 0", name="vacancy_requirement_version_positive"
        ),
        Index(
            "ix_requirement_versions_organization_vacancy",
            "organization_id",
            "vacancy_id",
        ),
        Index("ix_requirement_versions_vacancy_status", "vacancy_id", "status"),
        Index("ix_requirement_versions_source_document_id", "source_document_id"),
        Index("ix_requirement_versions_approved_by", "approved_by"),
        Index("ix_requirement_versions_created_by", "created_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    vacancy_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vacancies.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="draft", server_default="draft"
    )
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("vacancy_documents.id", ondelete="SET NULL")
    )
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_provider: Mapped[str | None] = mapped_column(String(120))
    extraction_model: Mapped[str | None] = mapped_column(String(160))
    extraction_prompt_version: Mapped[str | None] = mapped_column(String(120))
    source_text_hash: Mapped[str | None] = mapped_column(String(64))
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )

    vacancy: Mapped["Vacancy"] = relationship(back_populates="requirement_versions")
    requirements: Mapped[list["VacancyRequirement"]] = relationship(
        back_populates="version",
        cascade="all, delete-orphan",
        order_by="VacancyRequirement.id",
    )


class VacancyRequirement(Base):
    __tablename__ = "vacancy_requirements"
    __table_args__ = (
        CheckConstraint(
            "weight >= 0 AND weight <= 100", name="vacancy_requirement_weight_range"
        ),
        CheckConstraint(
            "minimum_value IS NULL OR minimum_value >= 0",
            name="vacancy_requirement_minimum_nonnegative",
        ),
        Index(
            "ix_vacancy_requirements_organization_version",
            "organization_id",
            "version_id",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vacancy_requirement_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    requirement_type: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_name: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    is_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    weight: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    minimum_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    unit: Mapped[str | None] = mapped_column(String(64))
    evidence: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default="now()",
    )

    version: Mapped["VacancyRequirementVersion"] = relationship(
        back_populates="requirements"
    )
