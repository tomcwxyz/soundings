"""Test that the theme seeder inserts the observation themes.

Requires a running Postgres test database (``soundings_test`` on port 5433)
that has already been migrated up to revision 0009.
"""

import pytest
from sqlalchemy import text

from soundings.db.engine import get_engine
from soundings.seed.themes import seed_themes

pytestmark = [pytest.mark.integration]

EXPECTED_KEYS = {
    "housing",
    "health",
    "mental_health",
    "employment",
    "education",
    "crime",
    "food_insecurity",
    "debt",
    "immigration_asylum",
    "digital_exclusion",
    "social_isolation",
    "climate_environment",
    "money",
    "population",
    "transport",
    "disability_care",
    "children_families",
    "local_support",
}


async def test_seed_themes_inserts_every_theme() -> None:
    """seed_themes inserts exactly the expected theme keys."""
    engine = get_engine()
    await seed_themes(engine)

    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT key FROM catalogue.theme ORDER BY key"))
        keys = {row[0] for row in result}

    assert keys == EXPECTED_KEYS


async def test_seed_themes_is_idempotent() -> None:
    """Running seed_themes twice leaves one row each (ON CONFLICT DO NOTHING)."""
    engine = get_engine()
    await seed_themes(engine)
    await seed_themes(engine)

    async with engine.connect() as conn:
        count = await conn.scalar(text("SELECT count(*) FROM catalogue.theme"))

    assert count == len(EXPECTED_KEYS)


async def test_themes_added_later_reach_an_existing_database() -> None:
    engine = get_engine()
    await seed_themes(engine)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM catalogue.theme WHERE key = 'transport'"))
    await seed_themes(engine)
    async with engine.connect() as conn:
        label = await conn.scalar(text("SELECT label FROM catalogue.theme WHERE key = 'transport'"))
    assert label == "Transport"
