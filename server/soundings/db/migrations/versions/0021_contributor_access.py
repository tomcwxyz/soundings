"""check contributors belong to the organisation they name

Revision ID: 0021_contributor_access
Revises: 0020_ask_spend
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021_contributor_access"
down_revision: str | Sequence[str] | None = "0020_ask_spend"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "access_request",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.func.gen_random_uuid(),
        ),
        # Null until approval for an organisation that is on no register.
        sa.Column("organisation_id", sa.String(length=64), sa.ForeignKey("data.organisation.id")),
        sa.Column("organisation_name", sa.Text(), nullable=False),
        sa.Column("place_id", sa.String(), sa.ForeignKey("geography.place.id")),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        schema="contribution",
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_access_request_waiting ON contribution.access_request "
        "(coalesce(organisation_id, lower(organisation_name)), email) WHERE approved_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_organisation_website_domain ON data.organisation "
        "((raw->>'website_domain')) WHERE raw->>'website_domain' IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX data.ix_organisation_website_domain")
    op.drop_table("access_request", schema="contribution")
