"""ohid.fingertips: public health figures from the Fingertips downloads."""

import csv
import io
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from soundings.adapters.ohid_fingertips.loader import FingertipsLoader, read_figures
from soundings.adapters.ohid_fingertips.mapping import load_fingertips_mapping
from soundings.contracts.temporal import parse_period
from soundings.db.engine import get_engine

SMOKING = "health.smoking_prevalence"
LIFE_FEMALE = "health.life_expectancy.female"
HEALTHY_LIFE = 90362  # not published for districts inside a county
MAPPINGS = load_fingertips_mapping()
BY_KEY = {m.indicator_key: m for m in MAPPINGS}
FIELDS = (
    "Indicator ID,Indicator Name,Area Code,Sex,Age,Category Type,Time period,Value,"
    "Value note,Time period range"
).split(",")


def _row(key: str, code: str, value: Any, **changes: str) -> dict[str, Any]:
    mapping = BY_KEY[key]
    return {
        "Indicator ID": mapping.indicator_id,
        "Indicator Name": mapping.name,
        "Area Code": code,
        "Sex": mapping.sex,
        "Age": mapping.age,
        "Category Type": "",
        "Time period": "2023 - 25",
        "Value": value,
        "Value note": "",
        "Time period range": "3y",
    } | {name.replace("_", " "): v for name, v in changes.items()}


def _csv(*rows: dict[str, Any]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


ENGLAND = _row(SMOKING, "E92000001", 10.28)


def test_every_catalogue_indicator_from_fingertips_is_mapped() -> None:
    from pathlib import Path

    import yaml

    path = Path(__file__).resolve().parents[2] / "catalogue" / "indicators.yaml"
    listed = {
        i["key"]
        for i in yaml.safe_load(path.read_text())["indicators"]
        if i["source_id"] == "ohid.fingertips"
    }
    assert set(BY_KEY) == listed


def test_keeps_only_the_three_year_figure_for_everyone_of_that_age() -> None:
    content = _csv(
        ENGLAND,
        _row(SMOKING, "E06000001", 13.15),
        _row(SMOKING, "E06000001", 12.0, Time_period="2025", Time_period_range="1y"),
        _row(SMOKING, "E06000001", 13.2, Age="All ages"),
        _row(SMOKING, "E06000001", 15.0, Sex="Male"),
        _row(SMOKING, "E06000001", 25.0, Category_Type="Housing tenure"),
        _row(SMOKING, "E06000001", ""),
    )
    figures = read_figures(content, [BY_KEY[SMOKING]])
    assert [(f.code, f.period, round(f.value, 4)) for f in figures] == [
        ("E92000001", "2023-01 to 2025-12", 0.1028),
        ("E06000001", "2023-01 to 2025-12", 0.1315),
    ]
    assert parse_period(figures[0].period).granularity == "range"


@pytest.mark.parametrize(
    ("note", "words"),
    [
        ("There is a data quality issue with this value", "few people"),
        ("Value based on provisional mortality and population data", "provisional"),
        ("Value for Cornwall and Isles of Scilly combined", "Cornwall and Isles of Scilly"),
        ("Something new", "Something new"),
        ("Value for Somerset Cty applied to Somerset UA", None),
    ],
)
def test_passes_on_warnings_about_a_figure(note: str, words: str | None) -> None:
    content = _csv(ENGLAND, _row(SMOKING, "E06000052", 13.0, Value_note=note))
    caveats = read_figures(content, [BY_KEY[SMOKING]])[1].caveats
    assert words in caveats[0] if words else caveats == []


@pytest.mark.parametrize(
    "note",
    [
        "Value not published for data quality reasons",
        "Value cannot be calculated as number of cases is too small",
        "Value suppressed for disclosure control due to small count",
        "Value missing in source data",
    ],
)
def test_a_withheld_figure_is_left_out_even_if_it_comes_as_zero(note: str) -> None:
    content = _csv(ENGLAND, _row(SMOKING, "E09000001", 0, Value_note=note))
    assert [f.code for f in read_figures(content, [BY_KEY[SMOKING]])] == ["E92000001"]


def test_refuses_a_different_measure_or_an_empty_download() -> None:
    wrong = _row(SMOKING, "E92000001", 80.0, Indicator_Name="Children receiving ASQ-3")
    with pytest.raises(ValueError, match="Children receiving"):
        read_figures(_csv(wrong), [BY_KEY[SMOKING]])
    with pytest.raises(ValueError, match="no figure for England"):
        read_figures(_csv(), [BY_KEY[SMOKING]])


def _site(*, broken: int | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        wanted = int(request.url.params["indicator_ids"])
        if wanted == broken:
            return httpx.Response(500)
        # Districts come in one download and counties in another; both have councils
        # that do both jobs, and England.
        districts = request.url.params["child_area_type_id"] == "501"
        if districts and wanted == HEALTHY_LIFE:
            return httpx.Response(200, content=_csv())
        own = "E07000008" if districts else "E10000003"
        rows = [
            _row(m.indicator_key, code, 50)
            for m in MAPPINGS
            if m.indicator_id == wanted
            for code in ("E92000001", "E08000035", own)
        ]
        return httpx.Response(200, content=_csv(*rows))

    return httpx.MockTransport(handler)


@pytest.mark.integration
async def test_loads_districts_and_counties_and_a_failure_changes_nothing() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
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
                "VALUES ('ohid.fingertips', 'x', 'x', 'OGL', 'loader', '{}') "
                "ON CONFLICT DO NOTHING"
            )
        )
        for key in BY_KEY:
            await conn.execute(
                text(
                    "INSERT INTO catalogue.indicator "
                    "(key, label, unit, source_id, available_at, caveats, related_keys) VALUES "
                    "(:k, 'x', 'x', 'ohid.fingertips', '{ltla24}', '[]', '{}') "
                    "ON CONFLICT DO NOTHING"
                ),
                {"k": key},
            )
        for place in (
            "ltla24:E08000035",
            "utla24:E08000035",
            "ltla24:E07000008",
            "utla24:E10000003",
            "country:E92000001",
        ):
            kind, _, code = place.partition(":")
            await conn.execute(
                text("INSERT INTO geography.place (id, type, code, name) VALUES (:i, :t, :c, 'x')"),
                {"i": place, "t": kind, "c": code},
            )

    async with httpx.AsyncClient(transport=_site()) as http:
        result = await FingertipsLoader(engine, http_client=http).load()
    assert result.rows_written == 5 * 4 + 4 * 2

    async with httpx.AsyncClient(transport=_site(broken=92443)) as http:
        with pytest.raises(httpx.HTTPStatusError):
            await FingertipsLoader(engine, http_client=http).load()
    async with engine.connect() as conn:
        places = await conn.execute(
            text("SELECT place_id, value FROM data.trend_point WHERE indicator_key = :k"),
            {"k": SMOKING},
        )
        stored = {r.place_id: float(r.value) for r in places}
    assert len(stored) == 5
    assert set(stored.values()) == {0.5}
