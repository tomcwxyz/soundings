"""remove free text from captured tool inputs

Revision ID: 0017_scrub_captured_free_text
Revises: 0016_observation_schema
Create Date: 2026-12-23

Earlier capture code kept a second copy of the question in the tool inputs. It
was stored even under minimal consent, and under full consent it missed name
redaction. This applies the same allowlist as
`soundings.capture.tool_inputs` to rows that were already stored.

The question itself, where consent was full, is kept in redacted form in
`natural_language_question`. The removed copies cannot be restored.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_scrub_captured_free_text"
down_revision: str | Sequence[str] | None = "0016_observation_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied rather than imported, so this migration never changes meaning.
_SAFE_KEYS = (
    "place_id place_ids context_place_ids indicator indicators indicator_key indicator_keys "
    "period period_from period_to as_of awarded_from awarded_to theme include geography_types "
    "child_type comparison_basis boundary_mode format sort_by limit offset funder_limit top_n "
    "year_from year_to amount_min amount_max funded_only refresh"
).split()

_FILTERED = """(
    SELECT COALESCE(jsonb_object_agg(e.key, e.value), '{{}}'::jsonb)
    FROM jsonb_each({column}) AS e
    WHERE e.key = ANY(:safe)
)"""


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE corpus.question_record SET tool_inputs_redacted = "  # noqa: S608
            + _FILTERED.format(column="tool_inputs_redacted")
            + " WHERE jsonb_typeof(tool_inputs_redacted) = 'object'"
        ),
        {"safe": _SAFE_KEYS},
    )
    conn.execute(
        sa.text(
            "UPDATE corpus.raw_record SET raw_payload = "  # noqa: S608
            "jsonb_set(raw_payload, '{tool_inputs}', "
            + _FILTERED.format(column="raw_payload->'tool_inputs'")
            + ") WHERE jsonb_typeof(raw_payload->'tool_inputs') = 'object'"
        ),
        {"safe": _SAFE_KEYS},
    )


def downgrade() -> None:
    """The removed text is gone for good; there is nothing to restore."""
