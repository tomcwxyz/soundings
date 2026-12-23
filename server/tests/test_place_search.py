"""Place search puts the place people usually mean first."""

import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import pytest
import pytest_asyncio
import yaml
from sqlalchemy import text

from soundings.db.engine import get_engine
from soundings.geography.search import ALIASES_PATH, NameMatch, normalise, search_places

pytestmark = pytest.mark.integration

PLACES = [
    ("country:E92000001", "England"),
    ("region:E12000003", "Yorkshire and The Humber"),
    ("region:E12000007", "London"),
    ("ltla24:E06000005", "Darlington"),
    ("ltla24:E06000010", "Kingston upon Hull, City of"),
    ("ltla24:E06000012", "North East Lincolnshire"),
    ("ltla24:E06000023", "Bristol, City of"),
    ("ltla24:E06000046", "Isle of Wight"),
    ("ltla24:E06000050", "Cheshire West and Chester"),
    ("ltla24:E06000063", "Cumberland"),
    ("ltla24:E06000064", "Westmorland and Furness"),
    ("ltla24:E06000065", "North Yorkshire"),
    ("utla24:E06000065", "North Yorkshire"),
    ("ltla24:E07000225", "Chichester"),
    ("ltla24:E08000013", "St. Helens"),
    ("ltla24:E08000025", "Birmingham"),
    ("ltla24:E09000001", "City of London"),
    ("ltla24:E09000012", "Hackney"),
    ("utla24:E09000012", "Hackney"),
    ("ltla24:E09000021", "Kingston upon Thames"),
    ("ltla24:W06000001", "Isle of Anglesey"),
    ("ltla24:W06000022", "Newport"),
    ("msoa21:E02000345", "Hackney 001"),
    ("msoa21:E02003012", "Bristol 001"),
    ("ward24:E05000001", "Hull Road"),
    ("ward24:E05000002", "St Helens"),
    ("ward24:E05000003", "Kingston"),
    ("ward24:E05000004", "Newport Central"),
    ("ward24:E05000005", "Park"),
    ("ward24:E05000006", "Hackney Wick"),
]
PARENTS = [
    ("ward24:E05000004", "ltla24:E06000046"),
    ("ward24:E05000005", "ltla24:E06000005"),
    ("ltla24:E09000012", "region:E12000007"),
    ("ltla24:E09000012", "country:E92000001"),
]


@pytest_asyncio.fixture(autouse=True)
async def _places() -> AsyncIterator[None]:
    async with get_engine().begin() as conn:
        for table in ("data.trend_point", "data.indicator_value", "geography.postcode"):
            await conn.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        await conn.execute(text("DELETE FROM geography.place_hierarchy"))
        await conn.execute(text("DELETE FROM geography.place"))
        for place_id, name in PLACES:
            place_type, code = place_id.split(":")
            await conn.execute(
                text("INSERT INTO geography.place (id, type, code, name) VALUES (:i, :t, :c, :n)"),
                {"i": place_id, "t": place_type, "c": code, "n": name},
            )
        for child, parent in PARENTS:
            await conn.execute(
                text("INSERT INTO geography.place_hierarchy (child_id, parent_id) VALUES (:c, :p)"),
                {"c": child, "p": parent},
            )
    yield
    async with get_engine().begin() as conn:
        await conn.execute(text("DELETE FROM geography.place_hierarchy"))
        await conn.execute(text("DELETE FROM geography.place"))


async def _search(query: str, **options: Any) -> list[NameMatch]:
    options = {"types": None, "limit": 10, "as_of": None} | options
    async with get_engine().connect() as conn:
        return await search_places(conn, query, **options)


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("hull", "ltla24:E06000010"),
        ("Bristol", "ltla24:E06000023"),
        ("City of Bristol", "ltla24:E06000023"),
        ("chester", "ltla24:E06000050"),
        ("st helens", "ltla24:E08000013"),
        ("Saint Helens", "ltla24:E08000013"),
        ("kingston", "ltla24:E09000021"),
        ("ynys mon", "ltla24:W06000001"),
        ("Ynys Môn", "ltla24:W06000001"),
        ("London", "region:E12000007"),
        ("city of london", "ltla24:E09000001"),
        ("London Borough of Hackney", "ltla24:E09000012"),
        ("hackney council", "ltla24:E09000012"),
        ("Hackney, London", "ltla24:E09000012"),
        ("hackn", "ltla24:E09000012"),
        ("birminham", "ltla24:E08000025"),
        ("Yorkshire & Humber", "region:E12000003"),
        ("newport", "ltla24:W06000022"),
        ("Newport, Isle of Wight", "ward24:E05000004"),
    ],
)
async def test_first_result(query: str, first: str) -> None:
    assert (await _search(query))[0].place_id == first


async def test_a_town_leads_to_its_council_and_says_so() -> None:
    [match] = await _search("grimsby")
    assert match.place_id == "ltla24:E06000012"
    assert match.note == (
        "Grimsby is in North East Lincolnshire. "
        "Figures are for the whole of North East Lincolnshire."
    )
    # A former council says nothing about today's boundaries when asking about the past.
    past = await _search("harrogate", as_of=date(2015, 1, 1))
    assert all(m.note is None for m in past)


async def test_an_area_of_several_councils_returns_each() -> None:
    matches = await _search("Cumbria")
    assert {m.place_id for m in matches} == {"ltla24:E06000063", "ltla24:E06000064"}
    assert matches[0].note == "Cumbria is made up of 2 councils, including Cumberland."


async def test_exact_places_have_no_note() -> None:
    assert (await _search("hull"))[0].note is None


async def test_a_council_held_at_two_tiers_appears_once() -> None:
    ids = [m.place_id for m in await _search("north yorkshire")]
    assert ids[0] == "ltla24:E06000065"
    assert "utla24:E06000065" not in ids
    assert [m.place_id for m in await _search("north yorkshire", types=["utla24"])] == [
        "utla24:E06000065"
    ]


async def test_numbered_neighbourhoods_only_appear_when_wanted() -> None:
    neighbourhood = "msoa21:E02000345"
    assert neighbourhood not in [m.place_id for m in await _search("hackney")]
    assert (await _search("hackney 001"))[0].place_id == neighbourhood
    assert (await _search("hackney", types=["msoa21"]))[0].place_id == neighbourhood


async def test_says_where_a_place_is() -> None:
    assert (await _search("park"))[0].within == "Darlington"
    assert (await _search("hackney"))[0].within == "London"
    assert (await _search("birmingham"))[0].within is None


@pytest.mark.parametrize("query", ["zzqx", "", "  ,  ", "%", "'; --", "council"])
async def test_nonsense_finds_nothing(query: str) -> None:
    assert await _search(query) == []


@pytest.mark.parametrize(
    "name",
    [
        "King's Lynn & West Norfolk",
        "King\u2019s Lynn",
        "St. Helens",
        "Saint Mary's, The Strand",
        "Ynys Môn",
        "Na h-Eileanan Siar",
        "Gŵyr / Tŵr",
        "The",
        "Theale and Bathes",
    ],
)
async def test_database_and_python_agree_on_the_form_compared(name: str) -> None:
    async with get_engine().connect() as conn:
        in_database = await conn.scalar(text("SELECT geography.search_name(:n)"), {"n": name})
    assert in_database == normalise(name)


def test_alias_file_is_consistent() -> None:
    data = yaml.safe_load(ALIASES_PATH.read_text(encoding="utf-8"))
    codes = [*data["same"], *data["inside"], *(c for cs in data["covers"].values() for c in cs)]
    assert all(re.fullmatch(r"[EWSN]\d{8}", code) for code in codes)
    for names in [*data["same"].values(), *data["inside"].values()]:
        normalised = [normalise(n) for n in names]
        assert all(normalised) and len(set(normalised)) == len(normalised)
    # YAML keeps the last of two equal keys, silently losing the first.
    for section in ALIASES_PATH.read_text(encoding="utf-8").split("\n\n# "):
        keys = re.findall(r"^  ([EWSN]\d{8}):", section, re.M)
        assert len(set(keys)) == len(keys)
