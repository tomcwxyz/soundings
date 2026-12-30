"""mhclg.live_tables loader: homelessness rates by council, region and England.

Reads two tables from each quarter's workbook:
- A1: households owed a duty to prevent or relieve homelessness, in the quarter.
- TA1: households in temporary accommodation, on the quarter's last day.
Both also give the number of households in the area, which makes the rate.
"""

import asyncio
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderAdapter, LoaderResult
from soundings.adapters.figures import Figure, replace_figures
from soundings.adapters.mhclg_homelessness.client import HomelessnessClient, Quarter
from soundings.adapters.spreadsheet import read_sheets

SOURCE_ID = "mhclg.live_tables"
# Three years and a quarter, so that the first and last are the same time of year.
MAX_QUARTERS = 13
ENGLAND = "E92000001"

# Sheet -> indicator, words in its title, and words in the heading of its count.
_TABLES = {
    "A1": (
        "housing.statutory_homelessness_rate",
        "initial assessment",
        "owed a prevention or relief duty",
    ),
    "TA1": (
        "housing.temporary_accommodation_rate",
        "type of temporary accommodation",
        "households in ta",
    ),
}
_HOUSEHOLDS = "households in area"  # in thousands
_CODE = re.compile(r"E\d{8}")


class HomelessnessLoader(LoaderAdapter):
    source_id = SOURCE_ID

    def __init__(self, engine: AsyncEngine, *, client: HomelessnessClient | None = None) -> None:
        super().__init__(engine)
        self._client = client or HomelessnessClient()

    async def load(self, run_id: str | None = None) -> LoaderResult:
        quarters = (await self._client.list_quarters())[:MAX_QUARTERS]
        if not quarters:
            raise ValueError("no quarterly homelessness tables on the GOV.UK page")
        figures: list[Figure] = []
        for quarter in quarters:
            content = await self._client.download(quarter)
            # Each workbook takes a few seconds to read.
            figures += await asyncio.to_thread(read_rates, content, quarter)
        return await replace_figures(
            self._engine, self.source_id, figures, place_types=["ltla24", "region", "country"]
        )


def read_rates(content: bytes, quarter: Quarter) -> list[Figure]:
    """Rates per 1,000 households. Raises ValueError if the tables aren't as expected."""
    sheets = read_sheets(content, list(_TABLES))
    figures: list[Figure] = []
    for name, (key, title_words, heading) in _TABLES.items():
        if name not in sheets:
            raise ValueError(f"homelessness table {name} is missing for {quarter.period}")
        rows = sheets[name]
        title = _tidy(rows[0])
        # TA1's title has only the date, which isn't always spelt correctly.
        when = quarter.name if name == "A1" else str(quarter.year)
        if title_words not in title or when not in title:
            raise ValueError(f"homelessness table {name} isn't for {quarter.period}: {title!r}")
        period = quarter.period if name == "A1" else quarter.end_date
        figures += [
            Figure(key=key, code=code, period=period, value=value)
            for code, value in _rates(name, rows, heading).items()
        ]
    return figures


def _rates(name: str, rows: list[list[Any]], heading: str) -> dict[str, float]:
    first = next((i for i, row in enumerate(rows) if row and row[0] == ENGLAND), None)
    if first is None:
        raise ValueError(f"homelessness table {name} has no row for England")
    # Older editions spread each heading over several rows.
    headings = [
        _tidy([row[column] for row in rows[1:first] if column < len(row)])
        for column in range(max(len(row) for row in rows[: first + 1]))
    ]
    columns = [
        next((i for i, h in enumerate(headings) if words in h), None)
        for words in (heading, _HOUSEHOLDS)
    ]
    rates: dict[str, float] = {}
    for row in rows[first:]:
        if not row or not _CODE.fullmatch(str(row[0])):
            continue
        count, households = (row[c] if c is not None and c < len(row) else None for c in columns)
        # Missing figures are ".." or "[x]", and hidden small ones "-" or "[c]".
        if isinstance(count, int | float) and isinstance(households, int | float) and households:
            rates[str(row[0])] = count / households
    if ENGLAND not in rates:
        raise ValueError(f"homelessness table {name} has no figure for England")
    return rates


def _tidy(cells: list[Any]) -> str:
    return " ".join(" ".join(str(c) for c in cells if c is not None).lower().split())
