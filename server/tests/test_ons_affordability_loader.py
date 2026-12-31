"""ons.affordability: house price to earnings ratios from ONS's yearly workbook."""

import io
from typing import Any

import httpx
import openpyxl
import pytest
from openpyxl.styles import Font
from sqlalchemy import text

from soundings.adapters.ons_affordability.loader import (
    DATASET_PATH,
    WEEKLY_PAY_CAVEAT,
    OnsAffordabilityLoader,
    read_ratios,
)
from soundings.db.engine import get_engine

MEDIAN = "housing.affordability_ratio"
LOWER = "housing.affordability_ratio_lower_quartile"
AREA_HEADER = ["Code", "Name", 2024, 2025, "5-Year Average"]
COUNCIL_HEADER = ["Country/Region code", "Country/Region name", "Local authority code"]
COUNCIL_HEADER += ["Local authority name", 2024, 2025, "5-Year Average", None]  # type: ignore[list-item]


def _council(code: str, *values: Any) -> list[Any]:
    return ["E12", "Region", code, "Name", *values, 9.9]


LEEDS = _council("E08000035", 6.58, 6.67)


def _workbook(councils: list[list[Any]], *, basis: str = "residence", bold: str = "") -> bytes:
    wb = openpyxl.Workbook()
    areas = {"1": "E12000003", "2": "E12000003", "3": "E10000014", "4": "E10000014"}
    for table in "123456":
        price = "median" if table in "135" else "lower quartile"
        sheet = wb.create_sheet(f"{table}c")
        sheet.append(
            [f"Table {table}c - Ratio of {price} house price to {price} gross annual {basis}-based"]
        )
        if table in areas:
            sheet.append(AREA_HEADER)
            sheet.append([areas[table], "Area", 5.0, 5.5, 9.9])
            continue
        sheet.append(COUNCIL_HEADER)
        for row in councils:
            sheet.append(row)
        sheet.append([None] * 6)
        if bold:
            sheet[bold].font = Font(bold=True)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_reads_each_year_and_leaves_out_gaps_and_averages() -> None:
    rows = read_ratios(_workbook([LEEDS, _council("E09000001", "[x]", 9.1)]))
    councils = {
        (r.code, r.period): r.value
        for r in rows
        if r.key == MEDIAN and r.code[:3] in ("E08", "E09")
    }
    assert councils == {
        ("E08000035", "2024"): 6.58,
        ("E08000035", "2025"): 6.67,
        ("E09000001", "2025"): 9.1,
    }
    assert {r.code for r in rows if r.key == LOWER} == {
        "E12000003",
        "E10000014",
        "E08000035",
        "E09000001",
    }


def test_marks_figures_based_on_weekly_pay() -> None:
    """ONS shows these only by putting them in bold."""
    rows = read_ratios(_workbook([LEEDS], bold="E3"))
    marked = {(r.code, r.period) for r in rows if r.caveats == [WEEKLY_PAY_CAVEAT]}
    assert marked == {("E08000035", "2024")}


@pytest.mark.parametrize("basis", ["workplace"])
def test_refuses_a_table_of_something_else(basis: str) -> None:
    with pytest.raises(ValueError, match="1c"):
        read_ratios(_workbook([LEEDS], basis=basis))


def _site(workbook: bytes) -> httpx.MockTransport:
    current = f"{DATASET_PATH}/current"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"{current}/data":
            return httpx.Response(200, json={"downloads": [{"file": "ratios.xlsx"}]})
        assert request.url.path == "/file"
        assert request.url.params["uri"] == f"{current}/ratios.xlsx"
        return httpx.Response(200, content=workbook)

    return httpx.MockTransport(handler)


async def _load(workbook: bytes) -> Any:
    async with httpx.AsyncClient(transport=_site(workbook)) as http:
        return await OnsAffordabilityLoader(get_engine(), http_client=http).load()


async def _seed() -> None:
    async with get_engine().begin() as conn:
        for table in (
            "data.trend_point",
            "data.indicator_value",
            "geography.postcode",
            "geography.place_hierarchy",
            "geography.place",
        ):
            await conn.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        await conn.execute(
            text(
                "INSERT INTO catalogue.source (id, label, publisher, licence, mode, rate_limit) "
                "VALUES ('ons.affordability', 'x', 'x', 'OGL', 'loader', '{}') "
                "ON CONFLICT DO NOTHING"
            )
        )
        for key in (MEDIAN, LOWER):
            await conn.execute(
                text(
                    "INSERT INTO catalogue.indicator "
                    "(key, label, unit, source_id, available_at, caveats, related_keys) VALUES "
                    "(:k, 'x', 'times yearly earnings', 'ons.affordability', "
                    "'{ltla24,utla24,region}', '[]', '{}') ON CONFLICT DO NOTHING"
                ),
                {"k": key},
            )
        for place in (
            "ltla24:E08000035",
            "utla24:E08000035",
            "utla24:E10000014",
            "region:E12000003",
            "ltla24:E08000019",
        ):
            kind, _, code = place.partition(":")
            await conn.execute(
                text("INSERT INTO geography.place (id, type, code, name) VALUES (:i, :t, :c, 'x')"),
                {"i": place, "t": kind, "c": code},
            )


async def _values(period: str = "2025") -> dict[str, float]:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT place_id, value FROM data.indicator_value "
                "WHERE indicator_key = :k AND period = :p"
            ),
            {"k": MEDIAN, "p": period},
        )
        return {r.place_id: float(r.value) for r in rows}


@pytest.mark.integration
async def test_loads_every_kind_of_place_with_its_history() -> None:
    await _seed()
    recoded = _council("E08000039", 5.0, 5.2)  # Sheffield, still E08000019 in our places
    unknown = _council("E99999999", 1.0, 1.0)
    result = await _load(_workbook([LEEDS, recoded, unknown]))

    assert await _values() == {
        "ltla24:E08000035": 6.67,
        "utla24:E08000035": 6.67,
        "utla24:E10000014": 5.5,
        "region:E12000003": 5.5,
        "ltla24:E08000019": 5.2,
    }
    assert result.rows_written == 5 * 2 * 2
    assert "E99999999" in result.notes
    async with get_engine().connect() as conn:
        trend = await conn.execute(
            text(
                "SELECT period FROM data.trend_point "
                "WHERE indicator_key = :k AND place_id = 'ltla24:E08000035' ORDER BY period"
            ),
            {"k": MEDIAN},
        )
        assert [r.period for r in trend] == ["2024", "2025"]


@pytest.mark.integration
async def test_a_new_edition_replaces_the_old_and_a_bad_one_changes_nothing() -> None:
    await _seed()
    await _load(_workbook([LEEDS]))
    await _load(_workbook([_council("E08000035", "[x]", 7.0)]))
    assert (await _values())["ltla24:E08000035"] == 7.0
    assert "ltla24:E08000035" not in await _values("2024")

    with pytest.raises(ValueError):
        await _load(_workbook([LEEDS], basis="workplace"))
    assert (await _values())["ltla24:E08000035"] == 7.0
