"""Saves the figures of a source that republishes its whole history each time."""

from collections import defaultdict
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderResult

CHUNK = 500

# A small boundary change in 2025 gave these councils new codes.
FORMER_CODES = {
    "E08000038": "E08000016",  # Barnsley
    "E08000039": "E08000019",  # Sheffield
}


class Figure(BaseModel):
    key: str
    code: str
    period: str
    value: float
    caveats: list[str] = Field(default_factory=list)


async def replace_figures(
    engine: AsyncEngine, source_id: str, figures: list[Figure], *, place_types: list[str]
) -> LoaderResult:
    """Swap everything held from a source for `figures`, as values and as trends."""
    retrieved_at = datetime.now(tz=UTC)
    async with engine.begin() as conn:
        place_ids: dict[str, list[str]] = defaultdict(list)
        for place in await conn.execute(
            text("SELECT id, code FROM geography.place WHERE type = ANY(:types)"),
            {"types": place_types},
        ):
            # A unitary council is both kinds of council, under one code.
            place_ids[place.code].append(place.id)

        unknown: set[str] = set()
        rows = []
        for figure in figures:
            code = figure.code
            if code not in place_ids:
                code = FORMER_CODES.get(code, code)
            if code not in place_ids:
                unknown.add(figure.code)
            rows += [
                {
                    "place_id": place_id,
                    "key": figure.key,
                    "period": figure.period,
                    "value": figure.value,
                    "caveats": figure.caveats,
                    "source_id": source_id,
                    "retrieved_at": retrieved_at,
                }
                for place_id in place_ids.get(code, [])
            ]

        for table in ("data.indicator_value", "data.trend_point"):
            await conn.execute(
                text(f"DELETE FROM {table} WHERE source_id = :source_id"),  # noqa: S608
                {"source_id": source_id},
            )
        for i in range(0, len(rows), CHUNK):
            chunk = rows[i : i + CHUNK]
            await conn.execute(
                text(
                    "INSERT INTO data.indicator_value (place_id, indicator_key, period, "
                    "value, source_id, retrieved_at, caveats) VALUES (:place_id, :key, "
                    ":period, :value, :source_id, :retrieved_at, :caveats)"
                ).bindparams(bindparam("caveats", type_=JSONB)),
                chunk,
            )
            await conn.execute(
                text(
                    "INSERT INTO data.trend_point (place_id, indicator_key, period, "
                    "value, revised, source_id, retrieved_at) VALUES (:place_id, :key, "
                    ":period, :value, false, :source_id, :retrieved_at)"
                ),
                chunk,
            )
    notes = f"places we don't hold: {', '.join(sorted(unknown))}" if unknown else None
    return LoaderResult(rows_written=len(rows), notes=notes)
