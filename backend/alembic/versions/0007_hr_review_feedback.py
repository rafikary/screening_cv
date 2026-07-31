"""Add append-only HR decisions and screening feedback.

Revision ID: 0007_hr_review_feedback
Revises: 0006_screening_engine
Create Date: 2026-07-31
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_hr_review_feedback"
down_revision: str | Sequence[str] | None = "0006_screening_engine"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "screening_decisions",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=True),
            nullable=False,
        ),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("screening_run_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=False),
        sa.Column("previous_decision_id", sa.BigInteger(), nullable=True),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("redacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "decision IN ('shortlist', 'hold', 'interview', 'reject')",
            name="screening_decision_value_allowed",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["screening_run_id"],
            ["screening_runs.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["previous_decision_id"],
            ["screening_decisions.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_screening_decisions_organization_run",
        "screening_decisions",
        ["organization_id", "screening_run_id", "created_at"],
    )
    op.create_index(
        "ix_screening_decisions_actor_user",
        "screening_decisions",
        ["actor_user_id"],
    )
    op.create_index(
        "ix_screening_decisions_previous",
        "screening_decisions",
        ["previous_decision_id"],
    )

    op.create_table(
        "screening_feedback",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=True),
            nullable=False,
        ),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("screening_run_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion_result_id", sa.BigInteger(), nullable=True),
        sa.Column("screening_evidence_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=False),
        sa.Column("feedback_type", sa.String(length=64), nullable=False),
        sa.Column("field_name", sa.String(length=120), nullable=False),
        sa.Column(
            "original_value_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "corrected_value_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("redacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "feedback_type IN "
            "('extraction_correction', 'match_correction', "
            "'evidence_correction', 'score_correction', 'ranking_correction')",
            name="screening_feedback_type_allowed",
        ),
        sa.CheckConstraint(
            "criterion_result_id IS NOT NULL OR feedback_type IN "
            "('extraction_correction', 'ranking_correction')",
            name="screening_feedback_criterion_required",
        ),
        sa.CheckConstraint(
            "screening_evidence_id IS NULL OR criterion_result_id IS NOT NULL",
            name="screening_feedback_evidence_requires_criterion",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["screening_run_id"],
            ["screening_runs.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["criterion_result_id"],
            ["screening_criterion_results.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["screening_evidence_id"],
            ["screening_evidence.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_screening_feedback_organization_run",
        "screening_feedback",
        ["organization_id", "screening_run_id", "created_at"],
    )
    op.create_index(
        "ix_screening_feedback_criterion",
        "screening_feedback",
        ["criterion_result_id"],
    )
    op.create_index(
        "ix_screening_feedback_evidence",
        "screening_feedback",
        ["screening_evidence_id"],
    )
    op.create_index(
        "ix_screening_feedback_actor_user",
        "screening_feedback",
        ["actor_user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_screening_feedback_actor_user",
        table_name="screening_feedback",
    )
    op.drop_index(
        "ix_screening_feedback_evidence",
        table_name="screening_feedback",
    )
    op.drop_index(
        "ix_screening_feedback_criterion",
        table_name="screening_feedback",
    )
    op.drop_index(
        "ix_screening_feedback_organization_run",
        table_name="screening_feedback",
    )
    op.drop_table("screening_feedback")

    op.drop_index(
        "ix_screening_decisions_previous",
        table_name="screening_decisions",
    )
    op.drop_index(
        "ix_screening_decisions_actor_user",
        table_name="screening_decisions",
    )
    op.drop_index(
        "ix_screening_decisions_organization_run",
        table_name="screening_decisions",
    )
    op.drop_table("screening_decisions")
