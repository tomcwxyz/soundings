"""record what Ask spends each day

Revision ID: 0020_ask_spend
Revises: 0019_withdraw_wrong_figures
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_ask_spend"
down_revision: str | Sequence[str] | None = "0019_withdraw_wrong_figures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ask_spend",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("spent_usd", sa.Float(), nullable=False),
        schema="cache",
    )


def downgrade() -> None:
    op.drop_table("ask_spend", schema="cache")
