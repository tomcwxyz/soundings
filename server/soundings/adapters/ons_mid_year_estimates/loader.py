"""ons.mid_year_estimates loader.

For each `population.*` indicator with `source_id == "ons.mid_year_estimates"`,
walks the supported geography levels, calls Nomis once per (level, place),
and upserts the response into `data.indicator_value`.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderAdapter, LoaderResult
from soundings.adapters.nomis.client import NomisClient
from soundings.adapters.nomis.mapping import NomisMapping, load_nomis_mapping
from soundings.db.models.data import IndicatorValue, TrendPoint

SOURCE_ID = "ons.mid_year_estimates"
DEFAULT_MAPPING_PATH = (
    Path(__file__).resolve().parent.parent.parent.parent.parent / "catalogue" / "nomis-mapping.yaml"
)

# When the mapping asks for `latest`, request a 10-year window so the loader
# can also populate `data.trend_point` for sparklines. Nomis returns every
# observation in the range in one call; we keep all years in indicator_value
# (the PK is (place, indicator, period)) and mirror them into trend_point.
TREND_WINDOW = "latestMINUS9-latest"


class OnsMidYearEstimatesLoader(LoaderAdapter):
    source_id = SOURCE_ID

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        nomis_client: NomisClient | None = None,
        indicator_keys: list[str] | None = None,
        mapping_path: Path | None = None,
        place_filter: list[str] | None = None,
    ) -> None:
        super().__init__(engine)
        self._nomis = nomis_client or NomisClient()
        self._indicator_keys = indicator_keys
        self._mapping_path = mapping_path or DEFAULT_MAPPING_PATH
        self._place_filter = place_filter

    async def load(self, run_id: str | None = None) -> LoaderResult:
        mappings = self._mappings_for_this_source()
        if self._indicator_keys is not None:
            keys = set(self._indicator_keys)
            mappings = [m for m in mappings if m.indicator_key in keys]

        rows_written = 0
        for mapping in mappings:
            rows_written += await self._load_one(mapping)
        return LoaderResult(rows_written=rows_written)

    def _mappings_for_this_source(self) -> list[NomisMapping]:
        return [m for m in load_nomis_mapping(self._mapping_path) if m.source_id == self.source_id]

    async def _load_one(self, mapping: NomisMapping) -> int:
        rows_written = 0
        for place_type in mapping.geography_type_codes:
            place_codes = await self._place_codes_for_type(place_type)
            for place_code in place_codes:
                obs = await self._fetch_observations(mapping, place_code)
                rows_written += await self._upsert_obs(mapping.indicator_key, place_type, obs)
                await self._upsert_trend_points(mapping.indicator_key, place_type, obs)
        return rows_written

    async def _place_codes_for_type(self, place_type: str) -> list[str]:
        async with self._engine.connect() as conn:
            params: dict[str, Any] = {"t": place_type}
            sql = "SELECT code FROM geography.place WHERE type = :t"
            if self._place_filter:
                sql += " AND id = ANY(:filter)"
                params["filter"] = self._place_filter
            rows = (await conn.execute(text(sql), params)).all()
        return [r.code for r in rows]

    async def _fetch_observations(
        self, mapping: NomisMapping, place_code: str
    ) -> list[dict[str, Any]]:
        # Default "latest" mappings widen to a 10-year window so we can also
        # write trend_point rows. Explicit periods (e.g. "2021") keep their
        # single-year semantics.
        configured = mapping.period or "latest"
        time = TREND_WINDOW if configured == "latest" else configured
        payload = await self._nomis.get_observations(
            dataset_id=mapping.dataset_id,
            geography=place_code,
            measures=mapping.measures,
            time=time,
            **mapping.extra_params,
        )
        obs: list[dict[str, Any]] = payload.get("obs", [])
        return _sum_by_place_and_period(obs) if mapping.computation == "sum" else obs

    async def _upsert_obs(
        self, indicator_key: str, place_type: str, obs: list[dict[str, Any]]
    ) -> int:
        if not obs:
            return 0
        rows = []
        retrieved = datetime.now(tz=UTC)
        for o in obs:
            geo_code = o.get("geography", {}).get("geogcode")
            if not geo_code:
                continue
            value = o.get("obs_value", {}).get("value")
            period = o.get("time", {}).get("description") or "latest"
            rows.append(
                {
                    "place_id": f"{place_type}:{geo_code}",
                    "indicator_key": indicator_key,
                    "period": str(period),
                    "value": value,
                    "source_id": self.source_id,
                    "retrieved_at": retrieved,
                    "loader_run_id": None,
                    "caveats": [],
                }
            )
        if not rows:
            return 0
        async with self._engine.begin() as conn:
            stmt = insert(IndicatorValue).values(rows)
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
        return len(rows)

    async def _upsert_trend_points(
        self, indicator_key: str, place_type: str, obs: list[dict[str, Any]]
    ) -> None:
        if not obs:
            return
        retrieved = datetime.now(tz=UTC)
        rows = []
        for o in obs:
            geo_code = o.get("geography", {}).get("geogcode")
            if not geo_code:
                continue
            value = o.get("obs_value", {}).get("value")
            period = o.get("time", {}).get("description")
            if not period:
                continue
            rows.append(
                {
                    "place_id": f"{place_type}:{geo_code}",
                    "indicator_key": indicator_key,
                    "period": str(period),
                    "value": value,
                    "revised": False,
                    "source_id": self.source_id,
                    "retrieved_at": retrieved,
                }
            )
        if not rows:
            return
        async with self._engine.begin() as conn:
            stmt = insert(TrendPoint).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=[
                    TrendPoint.place_id,
                    TrendPoint.indicator_key,
                    TrendPoint.period,
                ],
                set_={
                    "value": stmt.excluded.value,
                    "retrieved_at": stmt.excluded.retrieved_at,
                    "source_id": stmt.excluded.source_id,
                },
            )
            await conn.execute(stmt)


def _sum_by_place_and_period(obs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse one row per cell into one total per place and period.

    A total with a missing cell would be too low, so that period is dropped.
    """
    groups: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for o in obs:
        key = (o.get("geography", {}).get("geogcode"), o.get("time", {}).get("description"))
        groups.setdefault(key, []).append(o)
    out: list[dict[str, Any]] = []
    for group in groups.values():
        values = [o.get("obs_value", {}).get("value") for o in group]
        if any(v is None for v in values):
            continue
        out.append({**group[0], "obs_value": {"value": sum(float(v) for v in values)}})
    return out
