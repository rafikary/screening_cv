from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ScreeningFeedback(Base):
    __tablename__ = "screening_feedback"
    __table_args__ = (
        CheckConstraint(
            "feedback_type IN "
            "('extraction_correction', 'match_correction', "
            "'evidence_correction', 'score_correction', 'ranking_correction')",
            name="screening_feedback_type_allowed",
        ),
        CheckConstraint(
            "criterion_result_id IS NOT NULL OR feedback_type IN "
            "('extraction_correction', 'ranking_correction')",
            name="screening_feedback_criterion_required",
        ),
        CheckConstraint(
            "screening_evidence_id IS NULL OR criterion_result_id IS NOT NULL",
            name="screening_feedback_evidence_requires_criterion",
        ),
        Index(
            "ix_screening_feedback_organization_run",
            "organization_id",
            "screening_run_id",
            "created_at",
        ),
        Index(
            "ix_screening_feedback_criterion",
            "criterion_result_id",
        ),
        Index(
            "ix_screening_feedback_evidence",
            "screening_evidence_id",
        ),
        Index("ix_screening_feedback_actor_user", "actor_user_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    screening_run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("screening_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    criterion_result_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("screening_criterion_results.id", ondelete="RESTRICT"),
    )
    screening_evidence_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("screening_evidence.id", ondelete="RESTRICT"),
    )
    actor_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    feedback_type: Mapped[str] = mapped_column(String(64), nullable=False)
    field_name: Mapped[str] = mapped_column(String(120), nullable=False)
    original_value_json: Mapped[object] = mapped_column(JSONB, nullable=False)
    corrected_value_json: Mapped[object] = mapped_column(JSONB, nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    redacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
