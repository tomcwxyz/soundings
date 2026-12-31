"""CLI: `python -m soundings.loader.run [--once <source_id>]`.

APScheduler daemon that fires each catalogue.source's loader on its
refresh_cadence. The same image as `server` runs this with a different
ENTRYPOINT (Docker Compose `loader` service).
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable
from functools import partial

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.cron import CronTrigger  # type: ignore[import-untyped]
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderResult
from soundings.adapters.charity_commission.loader import CharityCommissionLoader
from soundings.adapters.companies_house.loader import CompaniesHouseLoader
from soundings.adapters.foe_green_space.loader import FoeGreenSpaceLoader
from soundings.adapters.gov_scot_geography.geometries_loader import (
    ScotDataZoneGeometriesLoader,
)
from soundings.adapters.gov_scot_geography.loader import ScotGeography2022Loader
from soundings.adapters.gov_wales_wimd2025.loader import Wimd2025Loader
from soundings.adapters.mhclg_homelessness.loader import HomelessnessLoader
from soundings.adapters.mhclg_imd2025.aggregation import aggregate_imd_to_ltla
from soundings.adapters.mhclg_imd2025.loader import MhclgImd2019Loader, MhclgImd2025Loader
from soundings.adapters.ohid_fingertips.loader import FingertipsLoader
from soundings.adapters.ons_affordability.loader import OnsAffordabilityLoader
from soundings.adapters.ons_census2021.loader import OnsCensus2021Loader
from soundings.adapters.ons_crime.loader import OnsCrimeLoader
from soundings.adapters.ons_geography.chains import ALL_CHAINS
from soundings.adapters.ons_geography.chd_hierarchy_loader import (
    OnsGeographyHistoricalHierarchyLoader,
)
from soundings.adapters.ons_geography.chd_places_loader import (
    OnsGeographyHistoricalPlacesLoader,
)
from soundings.adapters.ons_geography.chd_source import fetch_chd_archive
from soundings.adapters.ons_geography.geometries_loader import (
    OnsGeographyGeometriesLoader,
)
from soundings.adapters.ons_geography.hierarchy_loader import (
    OnsGeographyHierarchyLoader,
)
from soundings.adapters.ons_geography.places_loader import OnsGeographyPlacesLoader
from soundings.adapters.ons_mid_year_estimates.loader import OnsMidYearEstimatesLoader
from soundings.adapters.ons_nspl.loader import NsplLoader
from soundings.adapters.oscr.loader import OscrLoader
from soundings.adapters.ppfi.loader import PpfiLoader
from soundings.adapters.sport_england.loader import SportEnglandActiveLivesLoader
from soundings.capture.retention import delete_old_raw_records
from soundings.db.engine import get_engine
from soundings.grants.grantnav_refresh import GRANT_INDEX_REFRESH_CRON, refresh_grant_index
from soundings.grants.status import has_complete_grant_index
from soundings.loader.tracking import run_tracked_loader
from soundings.publication.automatic import PUBLICATION_CRON, publish_previous_month_if_due

LoaderCallable = Callable[[], Awaitable[LoaderResult | None]]
SourceLoader = Callable[[], Awaitable[LoaderResult]]
_log = logging.getLogger("soundings.loader")
GRANT_INDEX_JOB_ID = "threesixtygiving.grant_index"


def build_source_registry(engine: AsyncEngine) -> dict[str, LoaderCallable]:
    """Map source/internal-job IDs to idempotent loader coroutine factories."""

    async def _geography() -> LoaderResult:
        results = [
            await OnsGeographyPlacesLoader(engine).load(),
            await OnsGeographyHierarchyLoader(engine, chains=ALL_CHAINS).load(),
            await OnsGeographyGeometriesLoader(engine).load(),
        ]

        # CHD is ~36 MB. Fetch it once per combined geography refresh, create
        # terminated historical place identities first, then resolve hierarchy
        # edges against the expanded place spine using the same source bytes.
        chd_blob = await fetch_chd_archive()
        results.append(
            await OnsGeographyHistoricalPlacesLoader(engine).load_from_zip_bytes(chd_blob)
        )
        results.append(
            await OnsGeographyHistoricalHierarchyLoader(engine).load_from_zip_bytes(chd_blob)
        )

        # The legacy CodeChange loader is intentionally not part of the live
        # refresh. June 2026 CHD `Changes.csv` does not expose the old/new/type
        # semantics that model assumes; reinterpret it only once documented.
        return LoaderResult(
            rows_written=sum(result.rows_written for result in results),
            notes="; ".join(result.notes for result in results if result.notes) or None,
        )

    async def _mye() -> LoaderResult:
        return await OnsMidYearEstimatesLoader(engine).load()

    async def _census() -> LoaderResult:
        return await OnsCensus2021Loader(engine).load()

    async def _crime() -> LoaderResult:
        return await OnsCrimeLoader(engine).load()

    async def _affordability() -> LoaderResult:
        return await OnsAffordabilityLoader(engine).load()

    async def _homelessness() -> LoaderResult:
        return await HomelessnessLoader(engine).load()

    async def _fingertips() -> LoaderResult:
        return await FingertipsLoader(engine).load()

    async def _scot_boundaries2022() -> LoaderResult:
        return await ScotDataZoneGeometriesLoader(engine).load()

    async def _scot_geography2022() -> LoaderResult:
        return await ScotGeography2022Loader(engine).load()

    async def _wimd2025() -> LoaderResult:
        return await Wimd2025Loader(engine).load()

    async def _imd2025() -> LoaderResult:
        result = await MhclgImd2025Loader(engine).load()
        aggregates = await aggregate_imd_to_ltla(engine, source_id="mhclg.imd2025")
        return LoaderResult(
            rows_written=result.rows_written + aggregates,
            notes="; ".join(filter(None, [result.notes, f"{aggregates} LTLA aggregates"])),
        )

    async def _imd2019() -> LoaderResult:
        result = await MhclgImd2019Loader(engine).load()
        aggregates = await aggregate_imd_to_ltla(engine, source_id="mhclg.imd2019")
        return LoaderResult(
            rows_written=result.rows_written + aggregates,
            notes="; ".join(filter(None, [result.notes, f"{aggregates} LTLA aggregates"])),
        )

    async def _oscr() -> LoaderResult:
        return await OscrLoader(engine).load()

    async def _charity_commission() -> LoaderResult:
        return await CharityCommissionLoader(engine).load()

    async def _companies_house() -> LoaderResult:
        return await CompaniesHouseLoader(engine).load()

    async def _foe_green_space() -> LoaderResult:
        return await FoeGreenSpaceLoader(engine).load()

    async def _ppfi() -> LoaderResult:
        return await PpfiLoader(engine).load()

    async def _nspl() -> LoaderResult:
        return await NsplLoader(engine).load()

    async def _sport_england() -> LoaderResult:
        return await SportEnglandActiveLivesLoader(engine).load()

    async def _grant_index() -> None:
        await refresh_grant_index(engine)

    sources: dict[str, SourceLoader] = {
        "ons.geography": _geography,
        "ons.mid_year_estimates": _mye,
        "ons.census2021": _census,
        "ons.crime": _crime,
        "ons.affordability": _affordability,
        "mhclg.live_tables": _homelessness,
        "ohid.fingertips": _fingertips,
        "mhclg.imd2025": _imd2025,
        "gov_wales.wimd2025": _wimd2025,
        "gov_scot.geography2022": _scot_geography2022,
        "gov_scot.dz22_boundaries": _scot_boundaries2022,
        "mhclg.imd2019": _imd2019,
        "charity_commission": _charity_commission,
        "oscr": _oscr,
        "companies_house": _companies_house,
        "foe.green_space": _foe_green_space,
        "hasp.ppfi": _ppfi,
        "ons.nspl": _nspl,
        "sport_england": _sport_england,
    }

    registry: dict[str, LoaderCallable] = {
        source_id: partial(run_tracked_loader, engine, source_id, load)
        for source_id, load in sources.items()
    }
    # The internal grant importer already owns its full-corpus run records.
    registry[GRANT_INDEX_JOB_ID] = _grant_index
    return registry


async def build_scheduler(
    engine: AsyncEngine, registry: dict[str, LoaderCallable]
) -> AsyncIOScheduler:
    sched = AsyncIOScheduler()
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT id, refresh_cadence FROM catalogue.source WHERE mode = 'loader'")
            )
        ).all()
    for row in rows:
        loader = registry.get(row.id)
        if loader is None or not row.refresh_cadence:
            continue
        trigger = CronTrigger.from_crontab(row.refresh_cadence)
        sched.add_job(loader, trigger=trigger, id=row.id, name=row.id)

    # Full GrantNav index refresh is an internal materialisation job rather than
    # a catalogue source: `threesixtygiving` remains a passthrough source for
    # targeted API hydration. Default is weekly because the full export is large.
    grant_index_loader = registry.get(GRANT_INDEX_JOB_ID)
    if grant_index_loader is not None:
        sched.add_job(
            grant_index_loader,
            trigger=CronTrigger.from_crontab(GRANT_INDEX_REFRESH_CRON),
            id=GRANT_INDEX_JOB_ID,
            name=GRANT_INDEX_JOB_ID,
            max_instances=1,
            coalesce=True,
        )

    # Cross-source retention: daily at 04:00 UTC, deletes corpus.raw_record
    # rows older than 30 days. Not in catalogue.source (it's an internal job).
    async def _retention() -> None:
        await delete_old_raw_records(engine)

    sched.add_job(
        _retention,
        trigger=CronTrigger.from_crontab("0 4 * * *"),
        id="corpus.retention",
        name="corpus.retention",
    )

    async def _publish_corpus() -> None:
        await publish_previous_month_if_due()

    sched.add_job(
        _publish_corpus,
        trigger=CronTrigger.from_crontab(PUBLICATION_CRON),
        id="corpus.publication",
        name="corpus.publication",
    )
    return sched


async def _bootstrap_grant_index_if_needed(engine: AsyncEngine) -> bool:
    """Ensure a newly deployed loader does not wait until the next weekly cron.

    Returns True when a bootstrap import was attempted successfully, False when
    a complete corpus already exists or the bootstrap failed. Failures are
    logged and left visible through /healthz; they do not stop other loader jobs.
    """
    if await has_complete_grant_index(engine):
        return False

    _log.warning("No complete GrantNav index found; bootstrapping full corpus now")
    try:
        await refresh_grant_index(engine)
    except Exception:
        _log.exception("startup GrantNav full-index bootstrap failed")
        return False
    return True


async def _run_forever() -> None:
    engine = get_engine()
    registry = build_source_registry(engine)

    # Catch up a missed first-of-month run before starting the recurring
    # scheduler. Publication failures are already alerted by publish(); do not
    # take the source-loader daemon down if the snapshot cannot be written.
    try:
        await publish_previous_month_if_due()
    except Exception:
        _log.exception("startup corpus publication catch-up failed")

    sched = await build_scheduler(engine, registry)
    sched.start()
    grant_bootstrap = asyncio.create_task(
        _bootstrap_grant_index_if_needed(engine),
        name="grant-index-bootstrap",
    )
    try:
        # Sleep until cancelled — APScheduler runs in the same event loop.
        while True:
            await asyncio.sleep(3600)
    finally:
        if not grant_bootstrap.done():
            grant_bootstrap.cancel()
        sched.shutdown(wait=False)


async def _run_once(source_id: str) -> int:
    engine = get_engine()
    registry = build_source_registry(engine)
    loader = registry.get(source_id)
    if loader is None:
        print(f"[loader] unknown source_id: {source_id}", file=sys.stderr)
        return 1
    print(f"[loader] running {source_id} once")
    await loader()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="soundings-loader")
    parser.add_argument("--once", metavar="SOURCE_ID")
    args = parser.parse_args(argv)
    if args.once:
        return asyncio.run(_run_once(args.once))
    asyncio.run(_run_forever())
    return 0


if __name__ == "__main__":
    sys.exit(main())
