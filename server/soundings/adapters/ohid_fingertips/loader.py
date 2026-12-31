"""ohid.fingertips loader: health figures by council, region and England.

Fingertips gives most measures both for single years and as three-year averages.
We use only the averages: one year is too uncertain for many councils, and the two
can't be compared with each other.
"""

import asyncio
import csv
import io
import re
from collections import defaultdict

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderAdapter, LoaderResult
from soundings.adapters.figures import Figure, replace_figures
from soundings.adapters.ohid_fingertips.client import (
    COUNTIES_AND_UNITARIES,
    DISTRICTS_AND_UNITARIES,
    FingertipsClient,
)
from soundings.adapters.ohid_fingertips.mapping import FingertipsMapping, load_fingertips_mapping

SOURCE_ID = "ohid.fingertips"
ENGLAND = "E92000001"
_THREE_YEARS = "3y"
_PERIOD = re.compile(r"(\d{4}) - (\d{2})")

# Usually blank, but some of these come with a 0.
_WITHHELD = re.compile(r"Value (not published|cannot be calculated|suppressed|missing)")
_NOTES = {
    "There is a data quality issue with this value": (
        "Based on answers from very few people here, so treat it with extra care."
    ),
    "Value based on provisional mortality and population data": (
        "Based on provisional counts of deaths and population, so it may change."
    ),
}
# Notes that don't change how to read the figure, such as a county's becoming a
# unitary council with the same boundary.
_UNIMPORTANT_NOTE = re.compile(r"Value for .+ applied to .+|Confidence intervals .+")


class FingertipsLoader(LoaderAdapter):
    source_id = SOURCE_ID

    def __init__(
        self, engine: AsyncEngine, *, http_client: httpx.AsyncClient | None = None
    ) -> None:
        super().__init__(engine)
        self._client = FingertipsClient(http_client)

    async def load(self, run_id: str | None = None) -> LoaderResult:
        by_indicator: dict[int, list[FingertipsMapping]] = defaultdict(list)
        for mapping in load_fingertips_mapping():
            by_indicator[mapping.indicator_id].append(mapping)

        # The two downloads overlap, so keep one of each figure.
        figures: dict[tuple[str, str, str], Figure] = {}
        for indicator_id, mappings in by_indicator.items():
            area_types = [COUNTIES_AND_UNITARIES]
            if any(m.districts for m in mappings):
                area_types.append(DISTRICTS_AND_UNITARIES)
            downloads = await asyncio.gather(
                *(self._client.download(indicator_id, areas) for areas in area_types)
            )
            for content in downloads:
                for figure in await asyncio.to_thread(read_figures, content, mappings):
                    figures[figure.key, figure.code, figure.period] = figure
        return await replace_figures(
            self._engine,
            self.source_id,
            list(figures.values()),
            place_types=["ltla24", "utla24", "region", "country"],
        )


def read_figures(content: bytes, mappings: list[FingertipsMapping]) -> list[Figure]:
    """Three-year averages. Raises ValueError if the download isn't as expected."""
    wanted = {(m.indicator_id, m.sex, m.age): m for m in mappings}
    figures: list[Figure] = []
    for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline="")):
        mapping = wanted.get((int(row["Indicator ID"]), row["Sex"], row["Age"]))
        # A category is a breakdown, for example by housing tenure.
        if (
            mapping is None
            or row["Category Type"]
            or row["Time period range"] != _THREE_YEARS
            or not row["Value"]
            or _WITHHELD.match(row["Value note"])
        ):
            continue
        if row["Indicator Name"] != mapping.name:
            raise ValueError(
                f"Fingertips indicator {mapping.indicator_id} is {row['Indicator Name']!r}, "
                f"not {mapping.name!r}"
            )
        figures.append(
            Figure(
                key=mapping.indicator_key,
                code=row["Area Code"],
                period=_period(row["Time period"]),
                value=float(row["Value"]) / mapping.divide_by,
                caveats=_caveats(row["Value note"]),
            )
        )
    found = {f.key for f in figures if f.code == ENGLAND}
    if missing := [m.indicator_key for m in mappings if m.indicator_key not in found]:
        raise ValueError(f"Fingertips has no figure for England for {', '.join(missing)}")
    return figures


def _period(label: str) -> str:
    """ "2023 - 25" as whole months, the form other averages here use."""
    match = _PERIOD.fullmatch(label)
    if match is None:
        raise ValueError(f"unexpected Fingertips period {label!r}")
    first = int(match[1])
    return f"{first}-01 to {first + 2}-12"


def _caveats(note: str) -> list[str]:
    if not note or _UNIMPORTANT_NOTE.fullmatch(note):
        return []
    return [_NOTES.get(note, f"{note}.")]
