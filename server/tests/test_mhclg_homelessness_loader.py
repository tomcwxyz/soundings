"""mhclg.live_tables: homelessness rates from the quarterly council tables."""

import io
import zipfile
from typing import Any
from xml.sax.saxutils import escape

import httpx
import openpyxl
import pytest
from sqlalchemy import text

from soundings.adapters.mhclg_homelessness.client import (
    LIVE_TABLES_URL,
    HomelessnessClient,
    Quarter,
    quarters,
)
from soundings.adapters.mhclg_homelessness.loader import HomelessnessLoader, read_rates
from soundings.contracts.temporal import parse_period
from soundings.db.engine import get_engine

DUTY = "housing.statutory_homelessness_rate"
TEMPORARY = "housing.temporary_accommodation_rate"
Q2 = Quarter(year=2026, number=2, url="https://files/q2.ods")
Sheets = dict[str, list[list[Any]]]


def _new_layout(rows: list[list[Any]], *, when: str = "April to June 2026") -> Sheets:
    """Since late 2025: one row of headings. `rows` hold code, owed, in TA, households."""
    owed = "Assessed as owed a duty\n\nOwed a prevention or relief duty\n\nTotal"
    return {
        "Cover": [["Statutory homelessness"]],
        "A1": [
            [f"Table A1 - Number of households by initial assessment of homelessness, {when}"],
            [
                "Organisation Identification Code",
                "Area Name",
                "Initial assessments",
                owed,
                "Households in area\n\n(thousands)\n\n[note 5]",
            ],
            *[[code, "Name", 9999, owed_n, area] for code, owed_n, _, area in rows],
        ],
        "TA1": [
            [f"Table TA1 - Households by type of temporary accommodation provided, 30 {when[-9:]}"],
            [
                "Organisation Identification Code",
                "Area Name",
                "Households in TA\n\nTotal",
                "Households in area\n\n(thousands)",
                "Households in TA\n\n(per thousand)",
            ],
            *[[code, "Name", ta, area, 9999] for code, _, ta, area in rows],
        ],
    }


def _old_layout(rows: list[list[Any]], *, when: str = "April to June 2025") -> Sheets:
    """Before that: headings spread over several rows, with blank columns."""
    return {
        "A1": [
            [f"Table A1 - Number of households by initial assessment of homelessness {when}"],
            [None, None, None, "Grand Total"],
            [None, None, None, "Total initial assessments1,2", "Assessed as owed a duty"],
            [
                None,
                None,
                None,
                None,
                "Total owed a prevention or relief duty",
                "Number of households in area5(000s)",
            ],
            *[[code, "Name", None, 9999, owed_n, area] for code, owed_n, _, area in rows],
        ],
        "TA1": [
            [f"Table TA1 - Households by type of temporary accommodation provided {when[-9:]}"],
            [
                None,
                None,
                None,
                "Total number of households in TA1,2,3,4",
                "Number of households in area5(000s)",
            ],
            *[[code, "Name", None, ta, area] for code, _, ta, area in rows],
        ],
    }


def _ods(sheets: Sheets) -> bytes:
    def cell(value: Any) -> str:
        if value is None:
            return '<table:table-cell table:number-columns-repeated="1"/>'
        if isinstance(value, int | float):
            shown = f"{value:,.0f}"
            return (
                f'<table:table-cell office:value-type="float" office:value="{value}">'
                f"<text:p>{shown}</text:p></table:table-cell>"
            )
        lines = "".join(f"<text:p>{escape(line)}</text:p>" for line in value.split("\n"))
        return f"<table:table-cell>{lines}</table:table-cell>"

    tables = "".join(
        f'<table:table table:name="{name}">'
        + "".join(
            f"<table:table-row>{''.join(map(cell, row))}"
            '<table:table-cell table:number-columns-repeated="16000"/></table:table-row>'
            for row in rows
        )
        + '<table:table-row table:number-rows-repeated="1000000"><table:table-cell/>'
        "</table:table-row></table:table>"
        for name, rows in sheets.items()
    )
    ns = "urn:oasis:names:tc:opendocument:xmlns"
    xml = (
        f'<office:document-content xmlns:office="{ns}:office:1.0" xmlns:table="{ns}:table:1.0" '
        f'xmlns:text="{ns}:text:1.0"><office:body><office:spreadsheet>{tables}'
        "</office:spreadsheet></office:body></office:document-content>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("content.xml", xml)
    return buffer.getvalue()


def _xlsx(sheets: Sheets) -> bytes:
    wb = openpyxl.Workbook()
    for name, rows in sheets.items():
        sheet = wb.create_sheet(name)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


ENGLAND = ["E92000001", 80600, 136280, 24636.976]
LEEDS = ["E08000035", 1000, 100, 400.0]


@pytest.mark.parametrize("write", [_ods, _xlsx])
@pytest.mark.parametrize("layout", [_new_layout, _old_layout])
def test_reads_both_layouts_and_both_kinds_of_file(write: Any, layout: Any) -> None:
    rows = [ENGLAND, ["[z]", 1, 1, 1], LEEDS]
    figures = read_rates(write(layout(rows, when="April to June 2026")), Q2)
    found = {(f.key, f.code): (f.period, round(f.value, 3)) for f in figures}
    assert found == {
        (DUTY, "E92000001"): ("2026-Q2", 3.272),
        (DUTY, "E08000035"): ("2026-Q2", 2.5),
        (TEMPORARY, "E92000001"): ("2026-06-30", 5.532),
        (TEMPORARY, "E08000035"): ("2026-06-30", 0.25),
    }


@pytest.mark.parametrize("missing", ["..", "[x]", "[c]", "-", None])
def test_a_missing_figure_is_left_out_not_zero(missing: Any) -> None:
    rows = [ENGLAND, ["E08000022", missing, 0, 100.0]]
    codes = {(f.key, f.value) for f in read_rates(_ods(_new_layout(rows)), Q2) if "22" in f.code}
    assert codes == {(TEMPORARY, 0.0)}


def test_refuses_a_file_for_another_quarter_or_without_the_tables() -> None:
    with pytest.raises(ValueError, match="A1"):
        read_rates(_ods(_new_layout([ENGLAND], when="January to March 2026")), Q2)
    sheets = _new_layout([ENGLAND])
    del sheets["TA1"]
    with pytest.raises(ValueError, match="TA1"):
        read_rates(_ods(sheets), Q2)


def test_periods_can_be_put_into_words() -> None:
    assert parse_period(Q2.period).granularity == "quarter"
    assert parse_period(Q2.end_date).granularity == "day"
    assert Quarter(year=2025, number=4, url="").end_date == "2025-12-31"


def _title(title: str, url: str) -> dict[str, str]:
    return {"title": f"Detailed local authority level tables: {title}", "url": url}


def test_finds_the_quarterly_files_newest_first() -> None:
    page = [
        _title("financial year 2024-25", "year.ods"),
        _title("July to September 2025 (revised) - Accessible", "rounded.ods"),
        _title("July to September 2025 (revised)", "q3.ods"),
        _title("January to March 2026 (revised)", "q1.ods"),
        _title("April to June 2026", "q2.ods"),
        {"title": "Flows tables: 2019-20", "url": "flows.ods"},
    ]
    assert [(q.period, q.url) for q in quarters(page)] == [
        ("2026-Q2", "q2.ods"),
        ("2026-Q1", "q1.ods"),
        ("2025-Q3", "q3.ods"),
    ]


def _site(files: dict[str, tuple[str, bytes]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == LIVE_TABLES_URL:
            attachments = [_title(title, u) for u, (title, _) in files.items()]
            return httpx.Response(200, json={"details": {"attachments": attachments}})
        return httpx.Response(200, content=files[url][1])

    return httpx.MockTransport(handler)


async def _load(files: dict[str, tuple[str, bytes]]) -> Any:
    async with httpx.AsyncClient(transport=_site(files)) as http:
        client = HomelessnessClient(http_client=http)
        return await HomelessnessLoader(get_engine(), client=client).load()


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
                "VALUES ('mhclg.live_tables', 'x', 'x', 'OGL', 'loader', '{}') "
                "ON CONFLICT DO NOTHING"
            )
        )
        for key in (DUTY, TEMPORARY):
            await conn.execute(
                text(
                    "INSERT INTO catalogue.indicator "
                    "(key, label, unit, source_id, available_at, caveats, related_keys) VALUES "
                    "(:k, 'x', 'per 1,000 households', 'mhclg.live_tables', "
                    "'{ltla24,country}', '[]', '{}') ON CONFLICT DO NOTHING"
                ),
                {"k": key},
            )
        for place in ("ltla24:E08000035", "utla24:E08000035", "country:E92000001"):
            kind, _, code = place.partition(":")
            await conn.execute(
                text("INSERT INTO geography.place (id, type, code, name) VALUES (:i, :t, :c, 'x')"),
                {"i": place, "t": kind, "c": code},
            )


@pytest.mark.integration
async def test_loads_each_quarter_as_a_trend_and_a_bad_file_changes_nothing() -> None:
    await _seed()
    newer = ("April to June 2026", _ods(_new_layout([ENGLAND, LEEDS])))
    older_rows = [ENGLAND, ["E08000035", 800, "..", 400.0]]
    older = ("April to June 2025 (revised)", _xlsx(_old_layout(older_rows)))
    good = {"https://files/new.ods": newer, "https://files/old.xlsx": older}
    result = await _load(good)
    assert await _load(good) == result  # safe to repeat
    assert result.rows_written == 7

    bad = {"https://files/new.ods": ("April to June 2026", _ods({"Cover": [["x"]]}))}
    with pytest.raises(ValueError):
        await _load(bad)

    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT place_id, period, value FROM data.trend_point "
                "WHERE indicator_key = :k ORDER BY place_id, period"
            ),
            {"k": DUTY},
        )
        trend = [(r.place_id, r.period, round(float(r.value), 2)) for r in rows]
    assert trend == [
        ("country:E92000001", "2025-Q2", 3.27),
        ("country:E92000001", "2026-Q2", 3.27),
        ("ltla24:E08000035", "2025-Q2", 2.0),
        ("ltla24:E08000035", "2026-Q2", 2.5),
    ]


@pytest.mark.integration
async def test_fails_when_the_page_lists_no_quarterly_files() -> None:
    with pytest.raises(ValueError, match="no quarterly"):
        await _load({"https://files/year.ods": ("financial year 2024-25", b"")})
