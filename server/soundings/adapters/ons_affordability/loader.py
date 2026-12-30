"""ons.affordability loader: house prices as a multiple of yearly earnings.

ONS publishes one workbook each March with every year since 2002, and revises
earlier years in it, so each load replaces everything. The figures use the
earnings of people who live in a place, not of those who work there.
Open Government Licence v3.0.
"""

import io
import re
from collections.abc import Iterator
from typing import Any

import httpx
import openpyxl
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.adapters.base import LoaderAdapter, LoaderResult
from soundings.adapters.figures import Figure, replace_figures

SOURCE_ID = "ons.affordability"
ONS_HOST = "https://www.ons.gov.uk"
DATASET_PATH = (
    "/peoplepopulationandcommunity/housing/datasets/"
    "ratioofhousepricetoresidencebasedearningslowerquartileandmedian"
)

MEDIAN = "housing.affordability_ratio"
LOWER_QUARTILE = "housing.affordability_ratio_lower_quartile"
# Sheet -> indicator: countries and regions, then counties, then councils.
_SHEETS = {
    "1c": MEDIAN,
    "3c": MEDIAN,
    "5c": MEDIAN,
    "2c": LOWER_QUARTILE,
    "4c": LOWER_QUARTILE,
    "6c": LOWER_QUARTILE,
}
_TITLES = {
    MEDIAN: "ratio of median house price to median gross annual residence-based",
    LOWER_QUARTILE: (
        "ratio of lower quartile house price to lower quartile gross annual residence-based"
    ),
}
_CODE_HEADINGS = ("Code", "Local authority code")
_YEAR = re.compile(r"\d{4}")
_PLACE_TYPES = ["ltla24", "utla24", "region", "country"]

_ENGLAND_AND_WALES = "K04000001"  # together; not a place here

WEEKLY_PAY_CAVEAT = (
    "Yearly earnings weren't available for this place and year, so ONS scaled up weekly "
    "pay instead. It is less comparable with other figures."
)


class OnsAffordabilityLoader(LoaderAdapter):
    source_id = SOURCE_ID

    def __init__(
        self, engine: AsyncEngine, *, http_client: httpx.AsyncClient | None = None
    ) -> None:
        super().__init__(engine)
        self._http = http_client

    async def load(self, run_id: str | None = None) -> LoaderResult:
        if self._http is not None:
            content = await _download(self._http)
        else:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                content = await _download(client)
        figures = [f for f in read_ratios(content) if f.code != _ENGLAND_AND_WALES]
        return await replace_figures(
            self._engine, self.source_id, figures, place_types=_PLACE_TYPES
        )


async def _download(client: httpx.AsyncClient) -> bytes:
    page = await client.get(f"{ONS_HOST}{DATASET_PATH}/current/data")
    page.raise_for_status()
    files = [d["file"] for d in page.json()["downloads"] if d["file"].endswith(".xlsx")]
    if not files:
        raise ValueError("no .xlsx download on the ONS affordability page")
    workbook = await client.get(
        f"{ONS_HOST}/file", params={"uri": f"{DATASET_PATH}/current/{files[0]}"}
    )
    workbook.raise_for_status()
    return workbook.content


def read_ratios(content: bytes) -> list[Figure]:
    """Every published ratio. Raises ValueError if the tables aren't as expected."""
    workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ratios: list[Figure] = []
    for sheet, key in _SHEETS.items():
        if sheet not in workbook.sheetnames:
            raise ValueError(f"affordability table {sheet} is missing")
        found = _read_sheet(sheet, key, workbook[sheet].iter_rows())
        if not found:
            raise ValueError(f"affordability table {sheet} has no figures")
        ratios += found
    return ratios


def _read_sheet(sheet: str, key: str, rows: Iterator[Any]) -> list[Figure]:
    title = str(next(rows)[0].value)
    if _TITLES[key] not in " ".join(title.lower().split()):
        raise ValueError(f"affordability table {sheet} is not what we expect: {title!r}")
    headings = [str(cell.value) for cell in next(rows)]
    code_column = next((headings.index(h) for h in _CODE_HEADINGS if h in headings), None)
    if code_column is None:
        raise ValueError(f"affordability table {sheet} has no code column")
    years = [(i, h) for i, h in enumerate(headings) if _YEAR.fullmatch(h)]
    return [
        Figure(
            key=key,
            code=str(row[code_column].value).strip(),
            period=year,
            value=float(row[i].value),
            # ONS marks these only by putting them in bold.
            caveats=[WEEKLY_PAY_CAVEAT] if row[i].font.b else [],
        )
        for row in rows
        if len(row) > code_column and row[code_column].value
        for i, year in years
        # "[x]" means no figure.
        if i < len(row) and isinstance(row[i].value, int | float)
    ]
