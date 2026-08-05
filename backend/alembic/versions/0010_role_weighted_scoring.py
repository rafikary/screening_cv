"""Add role-weighted competitiveness, eligibility, and confidence details.

Revision ID: 0010_role_weighted_scoring
Revises: 0009_evidence_rating_contract
Create Date: 2026-08-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0010_role_weighted_scoring"
down_revision: str | Sequence[str] | None = "0009_evidence_rating_contract"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "screening_runs",
        sa.Column("competitiveness_score", sa.Numeric(5, 2), nullable=True),
    )
    op.add_column(
        "screening_runs",
        sa.Column("eligibility_status", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "screening_runs",
        sa.Column("must_have_met", sa.Integer(), nullable=True),
    )
    op.add_column(
        "screening_runs",
        sa.Column("must_have_total", sa.Integer(), nullable=True),
    )
    for column_name in (
        "critical_missing_json",
        "unclear_requirements_json",
        "strengths_json",
    ):
        op.add_column(
            "screening_runs",
            sa.Column(
                column_name,
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'[]'::jsonb"),
                nullable=False,
            ),
        )
    op.add_column(
        "screening_runs",
        sa.Column("scoring_profile", sa.String(length=80), nullable=True),
    )
    for column_name in ("scoring_dimensions_json", "confidence_details_json"):
        op.add_column(
            "screening_runs",
            sa.Column(
                column_name,
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'{}'::jsonb"),
                nullable=False,
            ),
        )

    op.execute(
        "UPDATE screening_runs SET competitiveness_score = final_score "
        "WHERE final_score IS NOT NULL"
    )
    op.create_check_constraint(
        "screening_run_competitiveness_range",
        "screening_runs",
        "competitiveness_score IS NULL OR "
        "(competitiveness_score >= 0 AND competitiveness_score <= 100)",
    )
    op.create_check_constraint(
        "screening_run_eligibility_status_allowed",
        "screening_runs",
        "eligibility_status IS NULL OR eligibility_status IN "
        "('eligible', 'needs_review', 'not_eligible')",
    )
    op.create_check_constraint(
        "screening_run_must_have_met_nonnegative",
        "screening_runs",
        "must_have_met IS NULL OR must_have_met >= 0",
    )
    op.create_check_constraint(
        "screening_run_must_have_total_nonnegative",
        "screening_runs",
        "must_have_total IS NULL OR must_have_total >= 0",
    )
    op.create_check_constraint(
        "screening_run_must_have_count_valid",
        "screening_runs",
        "must_have_met IS NULL OR must_have_total IS NULL OR "
        "must_have_met <= must_have_total",
    )

    op.add_column(
        "screening_criterion_results",
        sa.Column("score_dimension", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "screening_criterion_results",
        sa.Column("configured_weight", sa.Numeric(6, 2), nullable=True),
    )
    op.execute(
        "UPDATE screening_criterion_results "
        "SET score_dimension = requirement_type, configured_weight = weight"
    )
    op.alter_column(
        "screening_criterion_results",
        "score_dimension",
        nullable=False,
    )
    op.alter_column(
        "screening_criterion_results",
        "configured_weight",
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("screening_criterion_results", "configured_weight")
    op.drop_column("screening_criterion_results", "score_dimension")

    for constraint_name in (
        "screening_run_must_have_count_valid",
        "screening_run_must_have_total_nonnegative",
        "screening_run_must_have_met_nonnegative",
        "screening_run_eligibility_status_allowed",
        "screening_run_competitiveness_range",
    ):
        op.drop_constraint(constraint_name, "screening_runs", type_="check")
    op.drop_column("screening_runs", "confidence_details_json")
    op.drop_column("screening_runs", "scoring_dimensions_json")
    op.drop_column("screening_runs", "scoring_profile")
    op.drop_column("screening_runs", "strengths_json")
    op.drop_column("screening_runs", "unclear_requirements_json")
    op.drop_column("screening_runs", "critical_missing_json")
    op.drop_column("screening_runs", "must_have_total")
    op.drop_column("screening_runs", "must_have_met")
    op.drop_column("screening_runs", "eligibility_status")
    op.drop_column("screening_runs", "competitiveness_score")
