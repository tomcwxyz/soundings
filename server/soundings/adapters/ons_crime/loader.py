"""ons.crime loader: police recorded crime rates by council.

Uses the rates ONS publishes per Community Safety Partnership (Table C4). Most
partnerships cover exactly one council; see `council_rates` for the rest.
"""

import io
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

import openpyxl
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderAdapter, LoaderResult
from soundings.adapters.ons_crime.client import OnsCrimeClient

SOURCE_ID = "ons.crime"
MAX_EDITIONS = 12  # three years of rolling 12-month figures
UPSERT_CHUNK = 500

# Some crimes can't be matched to a council. Above this share of a force's
# crimes, its councils' rates are too low to show.
MAX_UNASSIGNED_SHARE = 0.10

POPULATION = "Population figures"
HOUSEHOLDS = "Household figures"
# Indicator -> (start of its column heading, what the rate is per 1,000 of).
_COLUMNS = {
    "crime.recorded_crime_rate": ("Total recorded crime", POPULATION),
    "crime.violence_rate": ("Violence against the person", POPULATION),
    "crime.residential_burglary_rate": ("Residential burglary (per 1,000 household", HOUSEHOLDS),
}

# The tables still list the districts that Cumbria's two councils replaced.
_SUCCESSORS = {
    "E06000063": ("E07000026", "E07000028", "E07000029"),  # Cumberland
    "E06000064": ("E07000027", "E07000030", "E07000031"),  # Westmorland and Furness
}
_SUCCESSOR_OF = {old: new for new, olds in _SUCCESSORS.items() for old in olds}

# Christchurch is still counted under Dorset rather than Bournemouth,
# Christchurch and Poole, so neither rate matches its council.
_WRONG_BOUNDARY = {"E06000058", "E06000059"}

Rates = dict[str, dict[str, float]]


class OnsCrimeLoader(LoaderAdapter):
    source_id = SOURCE_ID

    def __init__(self, engine: AsyncEngine, *, client: OnsCrimeClient | None = None) -> None:
        super().__init__(engine)
        self._client = client or OnsCrimeClient()

    async def load(self, run_id: str | None = None) -> LoaderResult:
        by_period: dict[str, Rates] = {}
        for uri in (await self._client.list_edition_uris())[:MAX_EDITIONS]:
            edition = await self._client.get_edition(uri)
            rates = council_rates(await self._client.download(edition))
            if rates is None:
                break  # council tables were added in 2024
            by_period[edition.period] = rates
        if not by_period or not next(iter(by_period.values())):
            raise RuntimeError("no council crime rates found in the latest ONS edition")

        written, skipped = await self._replace(by_period)
        notes = f"{skipped} values skipped (place not in spine)" if skipped else None
        return LoaderResult(rows_written=written, notes=notes)

    async def _replace(self, by_period: dict[str, Rates]) -> tuple[int, int]:
        """Replace each loaded period, so a figure that is now left out goes too."""
        retrieved_at = datetime.now(tz=UTC)
        rows = [
            {
                "place_id": f"ltla24:{code}",
                "key": key,
                "period": period,
                "value": value,
                "source_id": self.source_id,
                "retrieved_at": retrieved_at,
            }
            for period, rates in by_period.items()
            for code, values in rates.items()
            for key, value in values.items()
        ]
        async with self._engine.begin() as conn:
            known = {
                r.id
                for r in await conn.execute(
                    text("SELECT id FROM geography.place WHERE type = 'ltla24'")
                )
            }
            params = [r for r in rows if r["place_id"] in known]
            scope = {"source_id": self.source_id, "periods": list(by_period)}
            await conn.execute(
                text(
                    "DELETE FROM data.indicator_value "
                    "WHERE source_id = :source_id AND period = ANY(:periods)"
                ),
                scope,
            )
            await conn.execute(
                text(
                    "DELETE FROM data.trend_point "
                    "WHERE source_id = :source_id AND period = ANY(:periods)"
                ),
                scope,
            )
            for i in range(0, len(params), UPSERT_CHUNK):
                chunk = params[i : i + UPSERT_CHUNK]
                await conn.execute(
                    text(
                        "INSERT INTO data.indicator_value (place_id, indicator_key, period, "
                        "value, source_id, retrieved_at, caveats) VALUES (:place_id, :key, "
                        ":period, :value, :source_id, :retrieved_at, '[]'::jsonb)"
                    ),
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
        return len(params), len(rows) - len(params)


def council_rates(content: bytes) -> Rates | None:
    """Rates per council code, or None if the edition has no council tables.

    Leaves out partnerships that span several councils, and every council in a
    force that couldn't assign enough of its crimes to a council.
    """
    workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    sheets = {name.strip(): name for name in workbook.sheetnames}
    if "Table C2" not in sheets or "Table C4" not in sheets:
        return None
    unreliable = _forces_with_many_unassigned(_read(workbook[sheets["Table C2"]]))

    parts: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for index, row in enumerate(_read(workbook[sheets["Table C4"]])):
        code = str(row["Local Authority code"] or "").strip()
        if len(code) != 9 or code in _WRONG_BOUNDARY:
            continue
        if row["Police Force Area code"] in unreliable:
            continue
        council = _SUCCESSOR_OF.get(code, code)
        # Several rows can share a code, one per former district.
        part = code if council != code else str(index)
        parts[council][part] = row

    out: Rates = {}
    for council, rows in parts.items():
        if set(rows) != set(_SUCCESSORS.get(council, rows)):
            continue
        values = {
            key: rate
            for key, (heading, base) in _COLUMNS.items()
            if (rate := _combined_rate(list(rows.values()), heading, base)) is not None
        }
        if values:
            out[council] = values
    return out


def _read(sheet: Any) -> list[dict[str, Any]]:
    """Rows under the heading row, keyed by heading with whitespace tidied."""
    headings: list[str] | None = None
    rows: list[dict[str, Any]] = []
    for cells in sheet.iter_rows(values_only=True):
        if headings is None:
            tidy = [" ".join(str(c or "").split()) for c in cells]
            if "Local Authority code" in tidy:
                headings = tidy
        elif cells and cells[0]:
            rows.append(dict(zip(headings, cells, strict=False)))
    if headings is None:
        raise ValueError("crime table has no 'Local Authority code' heading")
    return rows


def _forces_with_many_unassigned(rows: list[dict[str, Any]]) -> set[str]:
    totals: Counter[str] = Counter()
    unassigned: Counter[str] = Counter()
    for row in rows:
        force = row["Police Force Area code"]
        crimes = _number(_column(row, "Total recorded crime")) or 0
        partnership = [
            str(row[f"Community Safety Partnership {part}"] or "").strip().lower()
            for part in ("code", "name")
        ]
        if any(p.startswith("unassigned") for p in partnership):
            unassigned[force] += int(crimes)
        elif not any(partnership):
            totals[force] += int(crimes)  # the force's own total row
    return {f for f, n in unassigned.items() if n > totals[f] * MAX_UNASSIGNED_SHARE}


def _combined_rate(rows: list[dict[str, Any]], heading: str, base: str) -> float | None:
    """The published rate, or the average weighted by population or households."""
    pairs = [(_number(_column(r, heading)), _number(_column(r, base))) for r in rows]
    if any(rate is None or not size for rate, size in pairs):
        return None
    if len(pairs) == 1:
        return pairs[0][0]
    return sum(r * s for r, s in pairs if r and s) / sum(s for _, s in pairs if s)


def _column(row: dict[str, Any], heading: str) -> Any:
    for name, value in row.items():
        if name.startswith(heading):
            return value
    raise ValueError(f"crime table has no {heading!r} column")


def _number(value: Any) -> float | None:
    """None for ONS shorthand such as [x] and [u1]."""
    return float(value) if isinstance(value, int | float) else None
