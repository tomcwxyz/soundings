"""withdraw indicators whose figures were wrong

- Crime rates counted crimes within a mile of a council's centre, then divided
  by the whole council's population.
- The housing affordability ratio read a dataset that counts jobs.
- Stored population density was total population, and "under 18" was ages 0-15.
  Both come back with the next census and mid-year estimate loads.

Revision ID: 0019_withdraw_wrong_figures
Revises: 0018_question_support
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_withdraw_wrong_figures"
down_revision: str | Sequence[str] | None = "0018_question_support"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WITHDRAWN = (
    "crime.recorded_crime_rate",
    "crime.violence_rate",
    "crime.asb_rate",
    "housing.affordability_ratio",
)
RELOADED = ("population.density", "population.age_structure.under_18")
# Cached responses hold the old scale, codes and shared employment entries.
STALE_CACHES = ("ons.aps", "dfe.explore", "police_uk")


def _run(sql: str, **params: object) -> None:
    statement = sa.text(sql)
    for name in params:
        statement = statement.bindparams(sa.bindparam(name, expanding=True))
    op.get_bind().execute(statement, {k: list(v) for k, v in params.items()})  # type: ignore[call-overload]


def upgrade() -> None:
    figures = WITHDRAWN + RELOADED
    _run("DELETE FROM data.trend_point WHERE indicator_key IN :keys", keys=figures)
    _run("DELETE FROM data.indicator_value WHERE indicator_key IN :keys", keys=figures)
    # Keep organisations' observations; only drop the link to a missing indicator.
    _run(
        "UPDATE data.observation SET indicator_key = NULL WHERE indicator_key IN :keys",
        keys=WITHDRAWN,
    )
    _run("DELETE FROM catalogue.indicator WHERE key IN :keys", keys=WITHDRAWN)
    _run("DELETE FROM cache.source_cache WHERE source_id IN :ids", ids=STALE_CACHES)
    _run("DELETE FROM catalogue.source WHERE id IN :ids", ids=("police_uk",))


def downgrade() -> None:
    """Intentionally irreversible; the deleted figures were wrong."""
