"""Add evidence critic and recruiter summary provenance.

Revision ID: 0011_critic_recruiter_summary
Revises: 0010_role_weighted_scoring
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011_critic_recruiter_summary"
down_revision: str | None = "0010_role_weighted_scoring"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "screening_runs",
        sa.Column("critic_version", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "screening_runs",
        sa.Column(
            "evidence_critic_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "screening_runs",
        sa.Column(
            "recruiter_summary_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("screening_runs", "recruiter_summary_json")
    op.drop_column("screening_runs", "evidence_critic_json")
    op.drop_column("screening_runs", "critic_version")
