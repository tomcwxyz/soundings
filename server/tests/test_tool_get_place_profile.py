import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from soundings.adapters.base import LoaderAdapter, LoaderResult
from soundings.adapters.mhclg_imd2025.adapter import MhclgImd2025Adapter
from soundings.adapters.ons_mid_year_estimates.adapter import OnsMidYearEstimatesAdapter
from soundings.db.engine import get_engine
from soundings.orchestration.orchestrator import IndicatorOrchestrator
from soundings.orchestration.registry import AdapterRegistry
from soundings.tools.get_place_profile import (
    GetPlaceProfileInput,
    GetPlaceProfileOutput,
    PeerComparison,
    _covers,
    get_place_profile,
)

pytestmark = pytest.mark.integration


class _BenchmarkTestAdapter(LoaderAdapter):
    """Reads from data.indicator_value, like every real loader adapter.
    Used only by the benchmark tests below."""

    source_id = "benchmark_test.source"

    async def load(self, run_id: str | None = None) -> LoaderResult:  # pragma: no cover
        return LoaderResult(rows_written=0)


async def _seed() -> None:
    engine = get_engine()
    now = datetime.now(tz=UTC)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM data.trend_point"))
        await conn.execute(text("DELETE FROM data.indicator_value"))
        await conn.execute(text("DELETE FROM data.loader_run"))
        await conn.execute(text("DELETE FROM geography.postcode"))
        await conn.execute(text("DELETE FROM geography.place_hierarchy"))
        await conn.execute(text("DELETE FROM geography.place"))
        await conn.execute(
            text(
                "INSERT INTO geography.place (id, type, code, name) "
                "VALUES ('ltla24:E06000004', 'ltla24', 'E06000004', 'Stockton-on-Tees')"
            )
        )
        run = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO data.loader_run "
                "(id, source_id, started_at, finished_at, status, rows_written) "
                "VALUES (:id, 'ons.mid_year_estimates', :s, :f, 'ok', 1)"
            ),
            {"id": run, "s": now - timedelta(minutes=5), "f": now},
        )
        await conn.execute(
            text(
                "INSERT INTO data.indicator_value "
                "(place_id, indicator_key, period, value, source_id, retrieved_at, caveats) VALUES "
                "('ltla24:E06000004', 'population.total', '2024', 200000, 'ons.mid_year_estimates', :ret, '[]'::jsonb)"
            ),
            {"ret": now},
        )


async def test_get_place_profile_resolves_population_domain() -> None:
    engine = get_engine()
    await _seed()

    registry = AdapterRegistry(engine)
    registry.register("ons.mid_year_estimates", OnsMidYearEstimatesAdapter)
    registry.register("mhclg.imd2025", MhclgImd2025Adapter)
    orchestrator = IndicatorOrchestrator(engine, registry)

    result = await get_place_profile(
        GetPlaceProfileInput(place_id="ltla24:E06000004", include=["population"]),
        orchestrator,
        engine,
    )
    assert result.place.id == "ltla24:E06000004"
    assert result.place.name == "Stockton-on-Tees"
    by_key = {v.indicator: v.value for v in result.indicators}
    assert by_key.get("population.total") == 200000
    # Every indicator value carries an explicit confidence label.
    assert all(
        iv.confidence in ("official", "modelled", "experimental") for iv in result.indicators
    )
    # MYE is a loader-mode source publishing official statistics.
    assert result.indicators[0].confidence == "official"


async def _seed_benchmark_universe(
    *,
    queried_value: float,
    peer_values: list[float],
    region_value: float,
    higher_is: str,
) -> None:
    """Seed an indicator with a queried LTLA + N LTLA peers + one region.

    The region is a different `place.type` and must be excluded from the
    peer universe. The queried place must not appear in its own denominator.
    """
    engine = get_engine()
    now = datetime.now(tz=UTC)
    queried_id = "ltla24:E06BENCH"
    peer_ids = [f"ltla24:E06PEER{i}" for i in range(len(peer_values))]
    region_id = "rgn24:E12000001"
    indicator_key = "benchmark_test.metric"
    source_id = "benchmark_test.source"

    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM data.trend_point"))
        await conn.execute(text("DELETE FROM data.indicator_value"))
        await conn.execute(text("DELETE FROM data.loader_run"))
        await conn.execute(text("DELETE FROM geography.postcode"))
        await conn.execute(text("DELETE FROM geography.place_hierarchy"))
        await conn.execute(text("DELETE FROM geography.place"))
        await conn.execute(
            text("DELETE FROM catalogue.indicator WHERE key = :k OR key LIKE 'benchmark_test.%'"),
            {"k": indicator_key},
        )
        await conn.execute(text("DELETE FROM catalogue.source WHERE id = :s"), {"s": source_id})
        await conn.execute(
            text(
                "INSERT INTO catalogue.source "
                "(id, label, publisher, licence, mode, rate_limit) "
                "VALUES (:s, 'bench', 'bench', 'CC0', 'loader', '{}'::jsonb)"
            ),
            {"s": source_id},
        )
        await conn.execute(
            text(
                "INSERT INTO catalogue.indicator "
                "(key, label, unit, higher_is, source_id, available_at, "
                " caveats, related_keys) "
                "VALUES (:k, 'bench', 'unit', :hi, :s, ARRAY['ltla24']::varchar[], "
                "'[]'::jsonb, ARRAY[]::varchar[])"
            ),
            {"k": indicator_key, "hi": higher_is, "s": source_id},
        )
        for pid, ptype, name in [
            (queried_id, "ltla24", "Queried Place"),
            (region_id, "rgn24", "Region"),
            *((p, "ltla24", f"Peer {i}") for i, p in enumerate(peer_ids)),
        ]:
            await conn.execute(
                text("INSERT INTO geography.place (id, type, code, name) VALUES (:id, :t, :c, :n)"),
                {"id": pid, "t": ptype, "c": pid.split(":")[1], "n": name},
            )
        run = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO data.loader_run "
                "(id, source_id, started_at, finished_at, status, rows_written) "
                "VALUES (:id, :s, :st, :ft, 'ok', 1)"
            ),
            {"id": run, "s": source_id, "st": now - timedelta(minutes=5), "ft": now},
        )
        rows = [
            (queried_id, queried_value),
            (region_id, region_value),
            *zip(peer_ids, peer_values, strict=True),
        ]
        for pid, val in rows:
            await conn.execute(
                text(
                    "INSERT INTO data.indicator_value "
                    "(place_id, indicator_key, period, value, source_id, "
                    " retrieved_at, caveats) "
                    "VALUES (:pid, :k, '2024', :v, :s, :ret, '[]'::jsonb)"
                ),
                {"pid": pid, "k": indicator_key, "v": val, "s": source_id, "ret": now},
            )


async def test_get_place_profile_attaches_peer_filtered_benchmark() -> None:
    """benchmark_percentile uses same-type peers only, excluding self.

    Queried value 25 vs LTLA peers (10, 20, 30, 40): two below, four total →
    p50. The region's value of 9999 must not pull the rank down; the
    queried place's own value must not appear in the denominator.
    """
    engine = get_engine()
    await _seed_benchmark_universe(
        queried_value=25,
        peer_values=[10, 20, 30, 40],
        region_value=9999,
        higher_is="worse",
    )

    registry = AdapterRegistry(engine)
    registry.register("benchmark_test.source", _BenchmarkTestAdapter)
    orchestrator = IndicatorOrchestrator(engine, registry)

    result = await get_place_profile(
        GetPlaceProfileInput(place_id="ltla24:E06BENCH", include=["benchmark_test"]),
        orchestrator,
        engine,
    )

    assert len(result.indicators) == 1
    ind = result.indicators[0]
    assert ind.indicator == "benchmark_test.metric"
    assert ind.value == 25
    assert ind.benchmark_percentile == 50.0
    assert ind.higher_is == "worse"


async def test_get_place_profile_benchmark_none_when_no_peers() -> None:
    """A place with no same-type peers gets None, not zero."""
    engine = get_engine()
    await _seed_benchmark_universe(
        queried_value=42,
        peer_values=[],
        region_value=999,
        higher_is="better",
    )

    registry = AdapterRegistry(engine)
    registry.register("benchmark_test.source", _BenchmarkTestAdapter)
    orchestrator = IndicatorOrchestrator(engine, registry)

    result = await get_place_profile(
        GetPlaceProfileInput(place_id="ltla24:E06BENCH", include=["benchmark_test"]),
        orchestrator,
        engine,
    )

    assert len(result.indicators) == 1
    assert result.indicators[0].benchmark_percentile is None
    assert result.indicators[0].higher_is == "better"


async def test_benchmark_ignores_other_years() -> None:
    engine = get_engine()
    await _seed_benchmark_universe(
        queried_value=25, peer_values=[10, 20, 30, 40], region_value=9999, higher_is="worse"
    )
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO data.indicator_value "
                "(place_id, indicator_key, period, value, source_id, retrieved_at, caveats) "
                "SELECT place_id, indicator_key, y, 1, source_id, retrieved_at, caveats "
                "FROM data.indicator_value, unnest(ARRAY['2022', '2023']) AS y "
                "WHERE period = '2024'"
            )
        )
    registry = AdapterRegistry(engine)
    registry.register("benchmark_test.source", _BenchmarkTestAdapter)

    result = await get_place_profile(
        GetPlaceProfileInput(place_id="ltla24:E06BENCH", include=["benchmark_test"]),
        IndicatorOrchestrator(engine, registry),
        engine,
    )

    assert result.indicators[0].benchmark_percentile == 50.0


async def _bench_profile(**options: object) -> GetPlaceProfileOutput:
    engine = get_engine()
    registry = AdapterRegistry(engine)
    registry.register("benchmark_test.source", _BenchmarkTestAdapter)
    return await get_place_profile(
        GetPlaceProfileInput.model_validate(
            {"place_id": "ltla24:E06BENCH", "include": ["benchmark_test"]} | options
        ),
        IndicatorOrchestrator(engine, registry),
        engine,
    )


async def _run(sql: str) -> None:
    async with get_engine().begin() as conn:
        await conn.execute(text(sql))


async def test_profile_explains_each_figure_and_compares_it() -> None:
    await _seed_benchmark_universe(
        queried_value=20, peer_values=[10, 20, 30, 41], region_value=9999, higher_is="worse"
    )
    await _run(
        "UPDATE catalogue.indicator SET label = 'Plain name', description = 'What it is.', "
        """caveats = '["series_break: Counted differently since 2020."]'::jsonb """
        "WHERE key = 'benchmark_test.metric'"
    )
    [figure] = (await _bench_profile()).indicators
    assert (figure.label, figure.description) == ("Plain name", "What it is.")
    assert figure.notes == ["Counted differently since 2020."]
    # A tie is neither below nor above.
    assert figure.peer_comparison == PeerComparison(peers=4, below=1, above=2, median=25)


async def test_profile_lists_what_is_missing_for_this_place_only() -> None:
    await _seed_benchmark_universe(
        queried_value=20, peer_values=[], region_value=1, higher_is="worse"
    )
    await _run(
        "INSERT INTO catalogue.indicator "
        "(key, label, unit, source_id, available_at, caveats, related_keys) "
        "SELECT 'benchmark_test.' || k, k, 'unit', source_id, a, '[]', ARRAY[]::varchar[] "
        "FROM catalogue.indicator, (VALUES ('absent', ARRAY['ltla24']), "
        "('neighbourhood_only', ARRAY['lsoa21'])) AS v(k, a) WHERE key = 'benchmark_test.metric'"
    )
    result = await _bench_profile()
    assert [m.label for m in result.missing] == ["absent"]
    assert not any("neighbourhood_only" in c for c in result.caveats)
    # Asked for by name, it says why there is no value.
    named = await _bench_profile(include=["benchmark_test.neighbourhood_only"])
    assert "INDICATOR_NOT_AVAILABLE_AT_LEVEL" in named.caveats[0]


async def test_a_source_that_fails_is_not_reported_as_having_no_figure() -> None:
    await _seed_benchmark_universe(
        queried_value=20, peer_values=[], region_value=1, higher_is="worse"
    )

    class _Broken(_BenchmarkTestAdapter):
        async def fetch_indicator(self, *args: object, **kwargs: object) -> None:
            raise RuntimeError("upstream is down")

    registry = AdapterRegistry(get_engine())
    registry.register("benchmark_test.source", _Broken)
    result = await get_place_profile(
        GetPlaceProfileInput(place_id="ltla24:E06BENCH", include=["benchmark_test"]),
        IndicatorOrchestrator(get_engine(), registry),
        get_engine(),
    )
    assert [f.indicator for f in result.failed] == ["benchmark_test.metric"]
    assert result.missing == []


async def test_profile_can_leave_out_slow_live_sources() -> None:
    await _seed_benchmark_universe(
        queried_value=20, peer_values=[], region_value=1, higher_is="worse"
    )
    assert (await _bench_profile(source_mode="stored")).indicators
    live = await _bench_profile(source_mode="live")
    assert live.indicators == [] and live.missing == []
    assert [n.indicator for n in live.not_requested] == ["benchmark_test.metric"]


async def test_profile_says_where_the_place_is() -> None:
    await _seed_benchmark_universe(
        queried_value=20, peer_values=[], region_value=1, higher_is="worse"
    )
    assert (await _bench_profile()).place.within is None
    await _run(
        "INSERT INTO geography.place (id, type, code, name) VALUES "
        "('utla24:E06BENCH', 'utla24', 'E06BENCH', 'Queried Place'), "
        "('region:E12000001', 'region', 'E12000001', 'North East'), "
        "('country:E92000001', 'country', 'E92000001', 'England')"
    )
    await _run(
        "INSERT INTO geography.place_hierarchy (child_id, parent_id) VALUES "
        "('ltla24:E06BENCH', 'country:E92000001'), ('ltla24:E06BENCH', 'region:E12000001'), "
        "('ltla24:E06BENCH', 'utla24:E06BENCH')"
    )
    within = (await _bench_profile()).place.within
    assert within is not None and within.name == "North East"


@pytest.mark.parametrize(
    ("source_id", "place_id", "expected"),
    [
        ("oscr", "ltla24:E06000004", False),
        ("oscr", "ltla24:S12000036", True),
        ("gov_wales.wimd2025", "lsoa21:E01000001", False),
        ("mhclg.imd2025", "lsoa21:W01000001", False),
        # Nothing else covers these places, so say it is missing.
        ("mhclg.imd2025", "ltla24:S12000036", True),
        ("sport_england", "ltla24:W06000015", True),
    ],
)
def test_other_nations_equivalents_are_not_missing(
    source_id: str, place_id: str, expected: bool
) -> None:
    assert _covers(source_id, place_id) is expected
