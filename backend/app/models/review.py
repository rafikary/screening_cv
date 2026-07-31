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
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ScreeningDecision(Base):
    __tablename__ = "screening_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('shortlist', 'hold', 'interview', 'reject')",
            name="screening_decision_value_allowed",
        ),
        Index(
            "ix_screening_decisions_organization_run",
            "organization_id",
            "screening_run_id",
            "created_at",
        ),
        Index("ix_screening_decisions_actor_user", "actor_user_id"),
        Index("ix_screening_decisions_previous", "previous_decision_id"),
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
    actor_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    previous_decision_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("screening_decisions.id", ondelete="SET NULL"),
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    redacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
