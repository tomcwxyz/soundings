"""record which questions matter to people

Revision ID: 0018_question_support
Revises: 0017_scrub_captured_free_text
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018_question_support"
down_revision: str | Sequence[str] | None = "0017_scrub_captured_free_text"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "question_support",
        sa.Column("question_record_id", postgresql.UUID(as_uuid=True), nullable=False),
        # SHA-256 of a random browser id. It is not the capture session id, so
        # support can't be traced to the questions a person asked.
        sa.Column("supporter", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("question_record_id", "supporter"),
        sa.ForeignKeyConstraint(
            ["question_record_id"], ["corpus.question_record.id"], ondelete="CASCADE"
        ),
        schema="corpus",
    )


def downgrade() -> None:
    op.drop_table("question_support", schema="corpus")
