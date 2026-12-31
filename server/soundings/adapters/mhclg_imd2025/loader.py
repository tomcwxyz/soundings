"""mhclg.imd2025 + mhclg.imd2019 loaders.

Downloads the IMD Excel workbooks, parses them via `parser.parse_imd_xlsx`, and
upserts the LSOA-level indicators into `data.indicator_value`. LTLA
aggregation is a separate step (see `aggregation.py`).

The 2019 loader is a small subclass that overrides `source_id`, the
URLs, and the period. Both sources coexist — `fetch_indicator(period=None)`
returns the latest period (so 2025 wins by default).
"""

from datetime import UTC, datetime

import httpx
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderAdapter, LoaderResult
from soundings.adapters.mhclg_imd2025.parser import COLUMN_TO_INDICATOR, parse_imd_xlsx
from soundings.db.models.data import IndicatorValue, TrendPoint

# URLs and periods pinned in ADR-0002. For both editions, MHCLG publishes the scores
# in File 5 and the overall decile in File 1. (File 2 has ranks and deciles only.)
_MEDIA = "https://assets.publishing.service.gov.uk/media/"
IMD2025_URLS = (
    _MEDIA + "691ded34513046b952c500bd/File_5_IoD2025_Scores_for_the_Indices_of_Deprivation.xlsx",
    _MEDIA + "691dece32c6b98ecdbc500d5/File_1_IoD2025_Index_of_Multiple_Deprivation.xlsx",
)
IMD2019_URLS = (
    _MEDIA + "5d8b3b51ed915d036a455aa6/File_5_-_IoD2019_Scores.xlsx",
    _MEDIA + "5d8b3abded915d0373d3540f/File_1_-_IMD2019_Index_of_Multiple_Deprivation.xlsx",
)


class MhclgImd2025Loader(LoaderAdapter):
    source_id = "mhclg.imd2025"
    urls = IMD2025_URLS
    period = "2025"

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(engine)
        self._client = http_client

    async def load(self, run_id: str | None = None) -> LoaderResult:
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=120.0, follow_redirects=True)
        try:
            blobs = []
            for url in self.urls:
                response = await client.get(url)
                response.raise_for_status()
                blobs.append(response.content)
        finally:
            if owns_client:
                await client.aclose()
        return await self.load_from_bytes(*blobs)

    # asyncpg caps a statement at 32_767 placeholders. Each record uses 8
    # columns, so 4_000 rows per batch gives comfortable headroom.
    _INSERT_BATCH_SIZE = 4_000

    async def load_from_bytes(self, *blobs: bytes) -> LoaderResult:
        by_area = {(r.lsoa_code, r.indicator_key): r for b in blobs for r in parse_imd_xlsx(b)}
        rows = list(by_area.values())
        missing = {key for key, _ in COLUMN_TO_INDICATOR} - {r.indicator_key for r in rows}
        if missing:
            raise ValueError(f"IMD {self.period}: no figures for {', '.join(sorted(missing))}")

        retrieved = datetime.now(tz=UTC)
        records = [
            {
                "place_id": f"lsoa21:{r.lsoa_code}",
                "indicator_key": r.indicator_key,
                "period": self.period,
                "value": r.value,
                "source_id": self.source_id,
                "retrieved_at": retrieved,
                "loader_run_id": None,
                "caveats": ["IMD covers England only."],
            }
            for r in rows
        ]
        # Skip rows whose LSOA isn't in our geography spine. Two cases:
        # (1) a `--light` seed only loaded a subset of LSOAs; (2) MHCLG's
        # workbook references an LSOA boundary version we haven't loaded
        # (notably IMD 2019 uses LSOA 2011 codes). FK to geography.place
        # would reject these anyway — filter explicitly to keep the loader
        # idempotent on partial geographies.
        async with self._engine.connect() as conn:
            existing = {
                row.id
                for row in (
                    await conn.execute(text("SELECT id FROM geography.place WHERE type = 'lsoa21'"))
                ).all()
            }
        records = [r for r in records if r["place_id"] in existing]
        if not records:
            return LoaderResult(rows_written=0, notes="no LSOAs in geography spine match")

        async with self._engine.begin() as conn:
            for start in range(0, len(records), self._INSERT_BATCH_SIZE):
                batch = records[start : start + self._INSERT_BATCH_SIZE]
                stmt = insert(IndicatorValue).values(batch)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[
                        IndicatorValue.place_id,
                        IndicatorValue.indicator_key,
                        IndicatorValue.period,
                    ],
                    set_={
                        "value": stmt.excluded.value,
                        "retrieved_at": stmt.excluded.retrieved_at,
                        "source_id": stmt.excluded.source_id,
                    },
                )
                await conn.execute(stmt)

        # Mirror LSOA-level rows into data.trend_point so get_trend can serve
        # cross-edition trends (2019 + 2025) once both loaders have run.
        trend_records = [
            {
                "place_id": r["place_id"],
                "indicator_key": r["indicator_key"],
                "period": r["period"],
                "value": r["value"],
                "revised": False,
                "source_id": r["source_id"],
                "retrieved_at": r["retrieved_at"],
            }
            for r in records
        ]
        async with self._engine.begin() as conn:
            for start in range(0, len(trend_records), self._INSERT_BATCH_SIZE):
                batch = trend_records[start : start + self._INSERT_BATCH_SIZE]
                tstmt = insert(TrendPoint).values(batch)
                tstmt = tstmt.on_conflict_do_update(
                    index_elements=[
                        TrendPoint.place_id,
                        TrendPoint.indicator_key,
                        TrendPoint.period,
                    ],
                    set_={
                        "value": tstmt.excluded.value,
                        "retrieved_at": tstmt.excluded.retrieved_at,
                        "source_id": tstmt.excluded.source_id,
                    },
                )
                await conn.execute(tstmt)
        return LoaderResult(rows_written=len(records))


class MhclgImd2019Loader(MhclgImd2025Loader):
    source_id = "mhclg.imd2019"
    urls = IMD2019_URLS
    period = "2019"
