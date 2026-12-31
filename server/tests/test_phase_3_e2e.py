"""Phase 3 server-side e2e — compare + trend through the real registry.

Per Phase 3 plan Task 42. Seeds three LTLAs with population.total values
plus a stored life-expectancy trend, then exercises:

- POST /v1/tools/compare_places — three places, indicator population.total,
  basis=percentile → ranked response (rank 1 = highest, percentile 0/50/100).
- POST /v1/tools/get_trend — one place, indicator health.life_expectancy.female
  → ordered three-point series with the right unit + source.

Both calls round-trip through the FastAPI lifespan-registered
AdapterRegistry — exactly what a real client sees.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from soundings.app import app
from soundings.db.engine import get_engine

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture(autouse=True)
async def _cleanup_phase_3_e2e() -> AsyncIterator[None]:
    yield
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM data.trend_point"))
        await conn.execute(text("DELETE FROM cache.source_cache"))


PLACES = [
    ("E06000001", "Hartlepool", 92_000.0),
    ("E06000004", "Stockton-on-Tees", 196_000.0),
    ("E06000005", "Darlington", 107_000.0),
]


async def _seed_three_ltlas() -> None:
    engine = get_engine()
    now = datetime.now(tz=UTC)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM data.indicator_value"))
        await conn.execute(text("DELETE FROM data.trend_point"))
        await conn.execute(text("DELETE FROM cache.source_cache"))
        await conn.execute(text("DELETE FROM geography.postcode"))
        await conn.execute(text("DELETE FROM geography.place_hierarchy"))
        await conn.execute(text("DELETE FROM geography.place"))
        for code, name, pop in PLACES:
            await conn.execute(
                text(
                    "INSERT INTO geography.place (id, type, code, name) "
                    "VALUES (:id, 'ltla24', :code, :name)"
                ),
                {"id": f"ltla24:{code}", "code": code, "name": name},
            )
            await conn.execute(
                text(
                    "INSERT INTO data.indicator_value "
                    "(place_id, indicator_key, period, value, source_id, "
                    "retrieved_at, caveats) VALUES "
                    "(:pid, 'population.total', '2024', :val, "
                    "'ons.mid_year_estimates', :ret, '[]'::jsonb)"
                ),
                {"pid": f"ltla24:{code}", "val": pop, "ret": now},
            )


async def _seed_life_expectancy(code: str) -> None:
    async with get_engine().begin() as conn:
        for first, value in ((2019, 80.6), (2020, 80.9), (2021, 81.2)):
            await conn.execute(
                text(
                    "INSERT INTO data.trend_point (place_id, indicator_key, period, value, "
                    "revised, source_id, retrieved_at) VALUES (:pid, "
                    "'health.life_expectancy.female', :period, :value, false, "
                    "'ohid.fingertips', :ret)"
                ),
                {
                    "pid": f"ltla24:{code}",
                    "period": f"{first}-01 to {first + 2}-12",
                    "value": value,
                    "ret": datetime.now(tz=UTC),
                },
            )


async def test_compare_places_ranks_three_ltlas_by_population() -> None:
    await _seed_three_ltlas()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                "/v1/tools/compare_places",
                json={
                    "place_ids": [f"ltla24:{p[0]}" for p in PLACES],
                    "indicators": ["population.total"],
                    "comparison_basis": "percentile",
                },
            )

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["results"]) == 1
    comparison = body["results"][0]
    assert comparison["indicator"] == "population.total"
    by_pid = {v["place_id"]: v for v in comparison["values"]}
    # Stockton (196k) > Darlington (107k) > Hartlepool (92k)
    assert by_pid["ltla24:E06000004"]["rank"] == 1
    assert by_pid["ltla24:E06000004"]["percentile"] == pytest.approx(100.0)
    assert by_pid["ltla24:E06000005"]["rank"] == 2
    assert by_pid["ltla24:E06000005"]["percentile"] == pytest.approx(50.0)
    assert by_pid["ltla24:E06000001"]["rank"] == 3
    assert by_pid["ltla24:E06000001"]["percentile"] == pytest.approx(0.0)


async def test_get_trend_returns_stored_life_expectancy() -> None:
    await _seed_three_ltlas()
    await _seed_life_expectancy("E06000004")

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                "/v1/tools/get_trend",
                json={
                    "place_id": "ltla24:E06000004",
                    "indicator": "health.life_expectancy.female",
                },
            )

    assert response.status_code == 200, response.text
    body = response.json()
    trend = body["trend"]
    assert trend is not None, f"no trend returned: {body}"
    assert trend["unit"] == "years"
    assert trend["source"]["source_id"] == "ohid.fingertips"
    assert len(trend["points"]) == 3
    periods = [p["period"] for p in trend["points"]]
    assert periods == sorted(periods)
    values = [p["value"] for p in trend["points"]]
    # Strictly increasing per the seeded payload.
    assert values == sorted(values)
    assert values[-1] == pytest.approx(81.2)
