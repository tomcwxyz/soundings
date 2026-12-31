"""ons.crime: council crime rates from ONS's Police Force Area data tables."""

import io
from typing import Any

import httpx
import openpyxl
import pytest
from sqlalchemy import text

from soundings.adapters.ons_crime.client import DATASET_PATH, OnsCrimeClient, period_label
from soundings.adapters.ons_crime.loader import OnsCrimeLoader, council_rates
from soundings.contracts.temporal import parse_period
from soundings.db.engine import get_engine

COUNT_HEADER = [
    "Police Force\nArea code",
    "Police Force\nArea name",
    "Community Safety\nPartnership code",
    "Community Safety\nPartnership name",
    "Local Authority code",
    "Local Authority name",
    "Total recorded crime\n (excluding fraud)",
]
RATE_HEADER = [
    *COUNT_HEADER[:6],
    "Population figures\n (mid-2024) \n- rounded to 100",
    "Household figures\n (mid-2021)\n - rounded to 100",
    "Total recorded crime\n (excluding fraud)",
    "Violence against the person",
    "Residential burglary (per 1,000 population)",
    "Residential burglary (per 1,000 household)",
]
LEEDS = ["F1", "Force", "C1", "Leeds", "E08000035", "Leeds", 800, 400, 113.1, 43.5, 3.0, 6.0]
UNASSIGNED = [
    "F1",
    "Force",
    None,
    "Unassigned Force",
    None,
    None,
    "[x]",
    "[x]",
    "[x]",
    "[x]",
    "[x]",
    "[x]",
]


def _workbook(rate_rows: list[list[Any]], unassigned: dict[str, int] | None = None) -> bytes:
    wb = openpyxl.Workbook()
    counts = wb.active
    counts.title = "Table C2"
    counts.append(["Table C2: Number of police recorded crimes"])
    counts.append(COUNT_HEADER)
    for force, n in (unassigned or {"F1": 0}).items():
        counts.append([force, "Force", None, None, None, None, 100])
        counts.append([force, "Force", None, "Unassigned Force", None, None, n])
    rates = wb.create_sheet("Table C4 ")  # ONS sometimes leaves a trailing space
    rates.append(["Table C4: Recorded crime rate per 1,000 population/households"])
    rates.append(RATE_HEADER)
    for row in rate_rows:
        rates.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _row(code: str | None, population: int, total: Any, *, force: str = "F1") -> list[Any]:
    return [
        force,
        "Force",
        "C",
        "Area",
        code,
        "Area",
        population,
        population,
        total,
        total,
        1.0,
        total,
    ]


def test_reads_the_published_rates() -> None:
    rates = council_rates(_workbook([LEEDS, UNASSIGNED]))
    assert rates == {
        "E08000035": {
            "crime.recorded_crime_rate": 113.1,
            "crime.violence_rate": 43.5,
            "crime.residential_burglary_rate": 6.0,
        }
    }


def test_leaves_out_forces_with_many_unassigned_crimes() -> None:
    """Medway showed 0.3 crimes per 1,000 when Kent could not assign its crimes."""
    content = _workbook(
        [_row("E06000035", 100, 0.3, force="KENT"), _row("E08000035", 100, 113.1, force="F1")],
        unassigned={"KENT": 45, "F1": 7},
    )
    assert list(council_rates(content)) == ["E08000035"]


def test_combines_former_districts_of_one_council() -> None:
    content = _workbook([_row("E06000060", 300, 40.0), _row("E06000060", 100, 80.0)])
    assert council_rates(content)["E06000060"]["crime.recorded_crime_rate"] == pytest.approx(50.0)


def test_former_cumbria_districts_become_the_new_councils() -> None:
    content = _workbook(
        [_row(c, 100, v) for c, v in (("E07000026", 30), ("E07000028", 60), ("E07000029", 90))]
        + [_row("E07000027", 100, 50)]
    )
    rates = council_rates(content)
    assert rates["E06000063"]["crime.recorded_crime_rate"] == pytest.approx(60.0)
    # Westmorland and Furness is missing two of its three former districts.
    assert list(rates) == ["E06000063"]


def test_leaves_out_areas_that_are_not_one_council() -> None:
    content = _workbook(
        [
            _row("Combined Local Authorities", 100, 50.0),
            _row("E06000058", 100, 50.0),  # still drawn without Christchurch
            _row("E06000059", 100, 50.0),  # still drawn with Christchurch
            _row("E09000001", 100, "[u1]"),
            UNASSIGNED,
        ]
    )
    assert council_rates(content) == {}


def test_editions_without_the_council_table_are_recognised() -> None:
    wb = openpyxl.Workbook()
    buffer = io.BytesIO()
    wb.save(buffer)
    assert council_rates(buffer.getvalue()) is None


def test_period_labels_sort_by_date_and_cover_twelve_months() -> None:
    assert period_label("year ending June 2026") == "2025-07 to 2026-06"
    assert period_label("Year ending December 2025") == "2025-01 to 2025-12"
    # As ONS published it, with two spaces.
    assert period_label("Year ending  September 2024") == "2023-10 to 2024-09"
    with pytest.raises(ValueError, match="edition"):
        period_label("June 2026")

    extent = parse_period("2025-07 to 2026-06")
    assert extent.granularity == "range"
    assert extent.reference_start is not None and extent.reference_end is not None
    assert (extent.reference_start.isoformat(), extent.reference_end.isoformat()) == (
        "2025-07-01",
        "2026-06-30",
    )


def _site(editions: dict[str, tuple[str, bytes]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"{DATASET_PATH}/data":
            uris = [{"uri": f"{DATASET_PATH}/{slug}"} for slug in editions]
            return httpx.Response(200, json={"datasets": uris})
        if path == "/file":
            slug = request.url.params["uri"].split("/")[-2]
            return httpx.Response(200, content=editions[slug][1])
        slug = path.split("/")[-2]
        return httpx.Response(
            200,
            json={
                "downloads": [{"file": "tables.xlsx"}],
                "description": {"edition": editions[slug][0]},
            },
        )

    return httpx.MockTransport(handler)


async def _seed_places() -> None:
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
                "VALUES ('ons.crime', 'x', 'x', 'OGL', 'loader', '{}') ON CONFLICT DO NOTHING"
            )
        )
        for key in ("recorded_crime_rate", "violence_rate", "residential_burglary_rate"):
            await conn.execute(
                text(
                    "INSERT INTO catalogue.indicator "
                    "(key, label, unit, source_id, available_at, caveats, related_keys) VALUES "
                    "(:k, 'x', 'per 1,000 population', 'ons.crime', '{ltla24}', '[]', '{}') "
                    "ON CONFLICT DO NOTHING"
                ),
                {"k": f"crime.{key}"},
            )
        await conn.execute(
            text(
                "INSERT INTO geography.place (id, type, code, name) "
                "VALUES ('ltla24:E08000035', 'ltla24', 'E08000035', 'Leeds')"
            )
        )


@pytest.mark.integration
async def test_loads_every_edition_as_a_trend() -> None:
    await _seed_places()
    no_council_table = io.BytesIO()
    openpyxl.Workbook().save(no_council_table)
    older = [*LEEDS[:8], 121.8, 47.3, 3.0, 7.0]
    site = _site(
        {
            "june2026": ("year ending June 2026", _workbook([LEEDS, _row("E99999999", 1, 1.0)])),
            "march2026": ("year ending March 2026", _workbook([older])),
            "march2024": ("year ending March 2024", no_council_table.getvalue()),
        }
    )
    async with httpx.AsyncClient(transport=site) as http:
        loader = OnsCrimeLoader(get_engine(), client=OnsCrimeClient(http_client=http))
        first = await loader.load()
        await loader.load()  # safe to repeat

    assert first.rows_written == 6
    latest = await loader.fetch_indicator("crime.recorded_crime_rate", "ltla24:E08000035", None)
    assert latest is not None
    assert (latest.value, latest.period) == (113.1, "2025-07 to 2026-06")
    async with get_engine().connect() as conn:
        trend = (
            await conn.execute(
                text(
                    "SELECT period, value FROM data.trend_point "
                    "WHERE indicator_key = 'crime.recorded_crime_rate' ORDER BY period"
                )
            )
        ).all()
    assert [(r.period, float(r.value)) for r in trend] == [
        ("2025-04 to 2026-03", 121.8),
        ("2025-07 to 2026-06", 113.1),
    ]


@pytest.mark.integration
async def test_a_changed_layout_fails_and_keeps_existing_figures() -> None:
    await _seed_places()
    good = _site({"june2026": ("year ending June 2026", _workbook([LEEDS]))})
    empty = io.BytesIO()
    openpyxl.Workbook().save(empty)
    bad = _site({"june2026": ("year ending June 2026", empty.getvalue())})
    async with httpx.AsyncClient(transport=good) as http:
        await OnsCrimeLoader(get_engine(), client=OnsCrimeClient(http_client=http)).load()
    async with httpx.AsyncClient(transport=bad) as http:
        loader = OnsCrimeLoader(get_engine(), client=OnsCrimeClient(http_client=http))
        with pytest.raises(RuntimeError, match="latest"):
            await loader.load()
    assert await loader.fetch_indicator("crime.violence_rate", "ltla24:E08000035", None)
