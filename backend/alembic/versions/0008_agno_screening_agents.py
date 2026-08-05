"""Add Agno screening orchestrator provenance.

Revision ID: 0008_agno_screening_agents
Revises: 0007_hr_review_feedback
Create Date: 2026-07-31
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_agno_screening_agents"
down_revision: str | Sequence[str] | None = "0007_hr_review_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "screening_runs",
        sa.Column("orchestrator_version", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "screening_runs",
        sa.Column(
            "orchestration_details_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("screening_runs", "orchestration_details_json")
    op.drop_column("screening_runs", "orchestrator_version")
