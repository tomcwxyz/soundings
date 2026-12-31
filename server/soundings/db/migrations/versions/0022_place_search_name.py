"""place names in the form that search compares

Revision ID: 0022_place_search_name
Revises: 0021_contributor_access
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022_place_search_name"
down_revision: str | Sequence[str] | None = "0021_contributor_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Must give the same result as soundings.geography.search.normalise().
    op.execute(
        r"""
        CREATE FUNCTION geography.search_name(name text) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
        RETURN trim(regexp_replace(regexp_replace(regexp_replace(
            replace(
                regexp_replace(normalize(lower(name), NFD), '[\u0300-\u036f\u2019''.]', '', 'g'),
                '&', ' and '
            ),
            '[^a-z0-9]+', ' ', 'g'),
            '\mthe\M ?', '', 'g'),
            '\msaint\M', 'st', 'g'))
        """
    )
    op.execute(
        "ALTER TABLE geography.place ADD COLUMN search_name text "
        "GENERATED ALWAYS AS (geography.search_name(name)) STORED"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE geography.place DROP COLUMN search_name")
    op.execute("DROP FUNCTION geography.search_name(text)")
