"""Add evidence-based rubric rating contract.

Revision ID: 0009_evidence_rating_contract
Revises: 0008_agno_screening_agents
Create Date: 2026-08-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0009_evidence_rating_contract"
down_revision: str | Sequence[str] | None = "0008_agno_screening_agents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "screening_criterion_results",
        sa.Column("rubric_rating", sa.SmallInteger(), nullable=True),
    )
    op.add_column(
        "screening_criterion_results",
        sa.Column(
            "missing_information_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "screening_criterion_rubric_rating_range",
        "screening_criterion_results",
        "rubric_rating IS NULL OR (rubric_rating >= 0 AND rubric_rating <= 5)",
    )

    op.add_column(
        "screening_evidence",
        sa.Column("evidence_type", sa.String(length=120), nullable=True),
    )
    op.execute(
        """
        UPDATE screening_evidence AS evidence
        SET evidence_type = COALESCE(chunks.chunk_type, evidence.section, 'legacy')
        FROM document_chunks AS chunks
        WHERE chunks.id = evidence.document_chunk_id
        """
    )
    op.execute(
        """
        UPDATE screening_evidence
        SET evidence_type = COALESCE(section, 'legacy')
        WHERE evidence_type IS NULL
        """
    )
    op.alter_column("screening_evidence", "evidence_type", nullable=False)


def downgrade() -> None:
    op.drop_column("screening_evidence", "evidence_type")
    op.drop_constraint(
        "screening_criterion_rubric_rating_range",
        "screening_criterion_results",
        type_="check",
    )
    op.drop_column("screening_criterion_results", "missing_information_json")
    op.drop_column("screening_criterion_results", "rubric_rating")
