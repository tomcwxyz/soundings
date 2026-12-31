"""Integration tests for the public question bank API."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text

from soundings.db.engine import get_engine
from soundings.http.question_bank import legacy_router, router

pytestmark = pytest.mark.integration


async def _clean() -> None:
    async with get_engine().begin() as conn:
        await conn.execute(text("DELETE FROM corpus.raw_record"))
        await conn.execute(text("DELETE FROM corpus.question_record"))


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    await _clean()
    app = FastAPI()
    app.state.engine = get_engine()
    app.include_router(router)
    app.include_router(legacy_router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac
    await _clean()


async def _seed(
    question: str | None,
    *,
    level: str = "full",
    review: str = "cleared",
    result: str = "ok",
    session: uuid.UUID | None = None,
) -> str:
    record_id = uuid.uuid4()
    async with get_engine().begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO corpus.question_record ("
                "id, timestamp, session_id, consent_version, capture_level, tool_called, "
                "natural_language_question, tool_inputs_redacted, geography_referenced, "
                "indicators_returned, sources_used, result_status, gap_signals, review_status"
                ") VALUES (:id, :ts, :sid, 'v1.0', :level, 'ask', :q, '{}'::jsonb, "
                "CAST(:geo AS jsonb), ARRAY['a.b'], ARRAY[]::varchar[], :result, "
                "ARRAY[]::varchar[], :review)"
            ),
            {
                "id": record_id,
                "ts": datetime.now(tz=UTC),
                "sid": session or uuid.uuid4(),
                "level": level,
                "q": question,
                "geo": json.dumps([{"id": "ltla24:L", "type": "ltla24", "name": "Testham"}]),
                "result": result,
                "review": review,
            },
        )
    return str(record_id)


async def test_questions_are_grouped_and_counted(client: httpx.AsyncClient) -> None:
    session = uuid.uuid4()
    await _seed("Where are the food banks in Testham?")
    await _seed("Food banks in testham", result="no_data")
    await _seed("Bus services?", session=session)
    await _seed("Bus services?", session=session)

    body = (await client.get("/v1/question-bank/questions")).json()

    assert body["total"] == 2
    first = body["questions"][0]
    assert first["people"] == 2
    assert first["people_unanswered"] == 1
    assert first["places"] == ["Testham"]
    assert first["indicators"] == ["a.b"]
    assert len(first["similar"]) == 1
    assert body["questions"][1]["people"] == 1
    assert str(session) not in json.dumps(body)


async def test_only_public_questions_appear(client: httpx.AsyncClient) -> None:
    await _seed("Flagged?", review="flagged")
    await _seed("Pending?", review="pending")
    await _seed("Minimal?", level="minimal")
    await _seed(None)
    assert (await client.get("/v1/question-bank/questions")).json()["total"] == 0


async def test_supporting_a_question_counts_each_browser_once(client: httpx.AsyncClient) -> None:
    question = await _seed("Damp housing?")
    for _ in range(2):
        assert (await client.post(f"/v1/question-bank/{question}/support")).status_code == 204

    async def first() -> dict[str, object]:
        response = await client.get("/v1/question-bank/questions?view=important")
        return dict(response.json()["questions"][0])

    assert ((await first())["supporters"], (await first())["supported_by_you"]) == (1, True)

    client.cookies.clear()
    assert (await first())["supported_by_you"] is False
    await client.post(f"/v1/question-bank/{question}/support")
    assert (await first())["supporters"] == 2

    assert (await client.delete(f"/v1/question-bank/{question}/support")).status_code == 204
    assert ((await first())["supporters"], (await first())["supported_by_you"]) == (1, False)


async def test_support_is_withdrawn_from_every_wording(client: httpx.AsyncClient) -> None:
    older = await _seed("Damp housing?")
    await client.post(f"/v1/question-bank/{older}/support")
    newer = await _seed("Is housing damp?")
    await client.delete(f"/v1/question-bank/{newer}/support")
    body = (await client.get("/v1/question-bank/questions")).json()
    assert body["questions"][0]["supporters"] == 0


async def test_hidden_questions_cannot_be_supported_or_revealed(client: httpx.AsyncClient) -> None:
    hidden = await _seed("Flagged?", review="flagged")
    assert (await client.post(f"/v1/question-bank/{hidden}/support")).status_code == 404
    assert (await client.post(f"/v1/question-bank/{uuid.uuid4()}/support")).status_code == 404


async def test_the_old_address_still_serves_recent_records(client: httpx.AsyncClient) -> None:
    await _seed("Damp housing?")
    old = await client.get("/v1/corpus/recent")
    new = await client.get("/v1/question-bank/recent")
    assert old.json() == new.json()
    assert old.json()["count"] == 1


async def test_unanswered_questions_by_topic(client: httpx.AsyncClient) -> None:
    person = uuid.uuid4()
    for question in ("How damp are homes?", "Who is being evicted?", "Are rents rising?"):
        await _seed(question, result="no_data", session=person)
    await _seed("How often do buses run?", result="partial")
    await _seed("How often do trams run?", result="ok")
    await _seed("Who sleeps rough?", result="no_data", review="flagged")

    body = (await client.get("/v1/question-bank/unanswered", params={"per_topic": 2})).json()

    assert [
        (t["key"], t["label"], t["people"], t["places"], t["total"]) for t in body["topics"]
    ] == [
        ("housing", "Housing", 1, 1, 3),
        ("transport", "Transport", 1, 1, 1),
    ]
    assert len(body["topics"][0]["questions"]) == 2
    assert body["topics"][1]["questions"][0]["question"] == "How often do buses run?"

    body = (await client.get("/v1/question-bank/unanswered", params={"topic": "housing"})).json()
    assert [t["key"] for t in body["topics"]] == ["housing"]
    assert len(body["topics"][0]["questions"]) == 3


@pytest_asyncio.fixture
async def observations() -> AsyncIterator[None]:
    """Four housing observations. The oldest is about the place people ask about."""

    async def clean() -> None:
        async with get_engine().begin() as conn:
            await conn.execute(text("DELETE FROM data.observation"))
            await conn.execute(text("DELETE FROM data.organisation WHERE id = 'qb-org'"))
            await conn.execute(text("DELETE FROM geography.place WHERE id LIKE 'ltla24:QB%'"))

    await clean()
    async with get_engine().begin() as conn:
        for key in ("housing", "health"):
            await conn.execute(
                text(
                    "INSERT INTO catalogue.theme (key, label, description) "
                    "VALUES (:key, 'Test', '') ON CONFLICT (key) DO NOTHING"
                ),
                {"key": key},
            )
        for code, name in (("QB1", "Testham"), ("QB2", "Elsewhere")):
            await conn.execute(
                text(
                    "INSERT INTO geography.place (id, type, code, name) "
                    "VALUES (:id, 'ltla24', :code, :name)"
                ),
                {"id": f"ltla24:{code}", "code": code, "name": name},
            )
        await conn.execute(
            text(
                "INSERT INTO data.organisation "
                "(id, name, classification, source_id, retrieved_at, raw) VALUES "
                "('qb-org', 'Testham Tenants', ARRAY[]::varchar[], 'ons.geography', now(), '{}')"
            )
        )
        for theme, place, day in (
            ("housing", "QB1", 1),
            ("housing", "QB2", 2),
            ("housing", "QB2", 3),
            ("housing", "QB2", 4),
            ("health", "QB1", 5),
        ):
            await conn.execute(
                text(
                    "INSERT INTO data.observation (id, organisation_id, place_id, period_start, "
                    "theme, statement, evidence_type, confidence, submitted_at) VALUES "
                    "(:id, 'qb-org', :place, '2026-01-01', :theme, :statement, "
                    "'qualitative', 'medium', :submitted)"
                ),
                {
                    "id": uuid.uuid4(),
                    "place": f"ltla24:{place}",
                    "theme": theme,
                    "statement": f"Seen on day {day}",
                    "submitted": datetime(2026, 1, day, tzinfo=UTC),
                },
            )
    yield
    await clean()


async def test_local_knowledge_sits_beside_the_gap(
    client: httpx.AsyncClient, observations: None
) -> None:
    await _seed("How damp are homes?", result="no_data")
    await _seed("How often do buses run?", result="no_data")
    await _seed("What is it like?", result="no_data")
    await _seed("Is there an NHS dentist?", result="ok")

    body = (await client.get("/v1/question-bank/unanswered")).json()

    topics = {t["key"]: t for t in body["topics"]}
    assert topics.keys() == {"housing", "transport", "other"}  # Health was answered.
    housing = topics["housing"]
    assert housing["accepts_observations"] is True
    assert housing["observations_total"] == 4
    # The place people asked about, then the newest.
    assert [o["statement"] for o in housing["observations"]] == [
        "Seen on day 1",
        "Seen on day 4",
        "Seen on day 3",
    ]
    assert housing["observations"][0]["organisation_name"] == "Testham Tenants"
    assert housing["observations"][0]["place_name"] == "Testham"
    assert topics["transport"]["accepts_observations"] is True
    assert topics["other"]["accepts_observations"] is False
    assert topics["transport"]["observations"] == []
