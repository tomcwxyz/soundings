"""What connected AI tools add to the question bank, over a real connection."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.sse import sse_client
from sqlalchemy import text
from sse_starlette.sse import AppStatus

from soundings.app import app
from soundings.ask import orchestrator
from soundings.ask.limits import AskLimitError
from soundings.capture.consent import CONNECTED_CONSENT_VERSION, CONSENT_BANNER_COPY
from soundings.core.config import get_settings
from soundings.db.engine import get_engine
from soundings.mcp import server as mcp_server
from soundings.question_bank.store import load_groups

pytestmark = pytest.mark.integration

LEEDS = "ltla24:E08000035"
HULL = "ltla24:E06000010"
QUESTION = "Is Leeds getting older?"


async def _clean() -> None:
    async with get_engine().begin() as conn:
        await conn.execute(text("DELETE FROM corpus.raw_record"))
        await conn.execute(text("DELETE FROM corpus.question_record"))


@pytest.fixture
async def base_url(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    monkeypatch.setattr(mcp_server, "_MCP_SERVER", None)
    # Shared by the whole process, and left set by the last test's server stopping.
    monkeypatch.setattr(AppStatus, "should_exit", False)
    async with get_engine().begin() as conn:
        for table in ("data.trend_point", "data.indicator_value", "geography.postcode"):
            await conn.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        await conn.execute(text("DELETE FROM geography.place_hierarchy"))
        await conn.execute(text("DELETE FROM geography.place"))
        for place_id, name in ((LEEDS, "Leeds"), (HULL, "Kingston upon Hull")):
            await conn.execute(
                text(
                    "INSERT INTO geography.place (id, type, code, name) "
                    "VALUES (:id, 'ltla24', :code, :name)"
                ),
                {"id": place_id, "code": place_id.split(":")[1], "name": name},
            )
    await _clean()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = uvicorn.Config(app, port=port, log_level="error", timeout_graceful_shutdown=1)
    server = uvicorn.Server(config)
    running = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp/sse"
    server.should_exit = True
    await running
    await _clean()


@asynccontextmanager
async def _connected(url: str) -> AsyncIterator[ClientSession]:
    async with sse_client(url) as streams, ClientSession(*streams) as session:
        await session.initialize()
        yield session


async def _records(ready: Callable[[list[Any]], bool] = bool) -> list[Any]:
    """Records are written after the answer, so wait for them."""
    rows: list[Any] = []
    for _ in range(60):
        async with get_engine().connect() as conn:
            rows = list(
                (
                    await conn.execute(
                        text(
                            "SELECT q.*, r.raw_payload FROM corpus.question_record q "
                            "JOIN corpus.raw_record r USING (id) ORDER BY q.timestamp"
                        )
                    )
                ).all()
            )
        if rows and all(row.review_status != "pending" for row in rows) and ready(rows):
            return rows
        await asyncio.sleep(0.05)
    return rows


def _population(**extra: Any) -> dict[str, Any]:
    return {"place_id": LEEDS, "indicators": ["population.total"], **extra}


@pytest.mark.parametrize("address", ["", "?share=none", "?share=everything"])
async def test_nothing_is_recorded_without_a_choice(base_url: str, address: str) -> None:
    async with _connected(base_url + address) as session:
        for tool in (await session.list_tools()).tools:
            assert "question" not in tool.inputSchema["properties"], tool.name
        # An AI tool might send it regardless.
        result = await session.call_tool("get_indicators", _population(question=QUESTION))
        assert not result.isError
        await asyncio.sleep(0.5)
    assert await _records(lambda rows: True) == []


async def test_minimal_sharing_records_the_lookup_but_never_the_question(base_url: str) -> None:
    async with _connected(f"{base_url}?share=minimal") as session:
        for tool in (await session.list_tools()).tools:
            assert "question" not in tool.inputSchema["properties"], tool.name
        await session.call_tool("get_indicators", _population(question=QUESTION))
        [record] = await _records()
    assert record.capture_level == "minimal"
    assert record.tool_called == "get_indicators"
    assert record.natural_language_question is None
    assert record.tool_inputs_redacted == {
        "place_id": LEEDS,
        "indicators": ["population.total"],
    }
    assert "older" not in json.dumps(record.raw_payload)


async def test_one_question_is_one_record_however_many_lookups(base_url: str) -> None:
    person = uuid4()
    async with _connected(f"{base_url}?share=full&id={person}") as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        assert "question" in tools["get_indicators"].inputSchema["properties"]
        assert "question" not in tools["get_indicators"].inputSchema.get("required", [])
        # Its own `query` is the question.
        assert "question" not in tools["ask"].inputSchema["properties"]

        await session.call_tool("find_place", {"query": "Leeds", "question": QUESTION})
        await session.call_tool("get_indicators", _population(question=QUESTION))
        await session.call_tool(
            "get_trend",
            {
                "place_id": HULL,
                "indicator": "population.age_structure.over_65",
                "question": QUESTION.lower(),
            },
        )
        [record] = await _records(lambda rows: len(rows[0].geography_referenced) == 2)

    assert record.session_id == person
    assert record.capture_level == "full"
    assert record.consent_version == CONNECTED_CONSENT_VERSION
    assert CONNECTED_CONSENT_VERSION in CONSENT_BANNER_COPY
    assert record.tool_called == "connected_ai"
    assert record.natural_language_question == QUESTION
    assert [p["name"] for p in record.geography_referenced] == ["Leeds", "Kingston upon Hull"]
    assert set(record.indicators_returned) == {
        "population.total",
        "population.age_structure.over_65",
    }


async def test_an_unanswered_question_is_reported_once(base_url: str) -> None:
    async with _connected(f"{base_url}?share=full") as session:
        tools = {tool.name for tool in (await session.list_tools()).tools}
        assert "report_unanswered" in tools
        await session.call_tool("get_indicators", _population(question=QUESTION))
        result = await session.call_tool(
            "report_unanswered", {"question": QUESTION, "answered": "partly", "place_id": HULL}
        )
        assert not result.isError
        # A lookup that works afterwards doesn't mean the question was answered.
        await session.call_tool("find_place", {"query": "Leeds", "question": QUESTION})
        [record] = await _records(lambda rows: rows[0].result_status == "partial")
        await asyncio.sleep(0.3)
        [record] = await _records()
    assert record.result_status == "partial"
    assert record.indicators_returned == ["population.total"]
    assert [p["name"] for p in record.geography_referenced] == ["Leeds", "Kingston upon Hull"]
    [group] = await load_groups(get_engine())
    assert (group.people, group.people_unanswered) == (1, 1)


async def test_a_question_can_be_reported_without_any_lookup(base_url: str) -> None:
    async with _connected(f"{base_url}?share=full") as session:
        await session.call_tool("report_unanswered", {"question": QUESTION, "answered": "no"})
        [record] = await _records()
    assert record.result_status == "no_data"
    assert record.natural_language_question == QUESTION


@pytest.mark.parametrize(
    "inputs",
    [{}, {"question": " ", "answered": "no"}, {"question": QUESTION, "answered": "maybe"}],
)
async def test_an_incomplete_report_is_refused(base_url: str, inputs: dict[str, Any]) -> None:
    async with _connected(f"{base_url}?share=full") as session:
        assert (await session.call_tool("report_unanswered", inputs)).isError
        await asyncio.sleep(0.3)
    assert await _records(lambda rows: True) == []


@pytest.mark.parametrize("address", ["", "?share=minimal"])
async def test_only_people_who_share_questions_can_report(base_url: str, address: str) -> None:
    async with _connected(base_url + address) as session:
        assert "report_unanswered" not in {t.name for t in (await session.list_tools()).tools}
        result = await session.call_tool(
            "report_unanswered", {"question": QUESTION, "answered": "no"}
        )
        assert result.isError
        await asyncio.sleep(0.3)
    assert await _records(lambda rows: True) == []


async def test_one_person_counts_once_across_conversations(base_url: str) -> None:
    for address in (f"?share=full&id={UUID(int=7)}",) * 2 + ("?share=full",):
        async with _connected(base_url + address) as session:
            await session.call_tool("get_indicators", _population(question=QUESTION))
    assert len(await _records(lambda rows: len(rows) == 3)) == 3
    [group] = await load_groups(get_engine())
    assert group.people == 2


async def test_personal_details_are_removed(base_url: str) -> None:
    async with _connected(f"{base_url}?share=full") as session:
        await session.call_tool(
            "get_indicators", _population(question="What is it like near LS6 2AB?")
        )
        [record] = await _records()
    assert "2AB" not in record.natural_language_question


async def test_a_long_message_is_not_taken_for_a_question(base_url: str) -> None:
    async with _connected(f"{base_url}?share=full") as session:
        await session.call_tool("get_indicators", _population(question="private " * 200))
        [record] = await _records()
    assert record.capture_level == "minimal"
    assert "private" not in json.dumps(record.raw_payload)


async def test_a_failed_lookup_is_reported_and_recorded(base_url: str) -> None:
    async with _connected(f"{base_url}?share=minimal") as session:
        result = await session.call_tool("get_indicators", {"place_id": LEEDS})
        assert result.isError
        [record] = await _records()
    assert record.result_status == "error"


# --- The `ask` tool, which costs money --------------------------------------


@pytest.fixture
def ask_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"anthropic_api_key": "test"})
    monkeypatch.setattr(mcp_server, "get_settings", lambda: settings)


async def test_ask_keeps_to_the_limits(
    base_url: str, ask_enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Full:
        async def start(self, visitor: str | None) -> None:
            raise AskLimitError("daily_budget", "Ask has reached its limit for today")

    def _spend(_: str) -> Any:
        raise AssertionError("the model must not be called")

    monkeypatch.setattr(app.state, "ask_limits", _Full())
    monkeypatch.setattr(orchestrator, "get_anthropic_client", _spend)
    async with _connected(base_url) as session:
        result = await session.call_tool("ask", {"query": f"A new question {uuid4()}"})
    assert result.isError
    assert "reached its limit for today" in result.content[0].text  # type: ignore[union-attr]


async def test_ask_records_its_question(
    base_url: str, ask_enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Run:
        def __init__(self, **_: Any) -> None: ...

        async def run(self, query: str, callback: Any) -> None:
            for event in (
                {"type": "block", "block": {"type": "map", "place_id": LEEDS}},
                {"type": "sources", "sources": [{"source_id": "ons.mid_year_estimates"}]},
                {"type": "outcome", "answered": "no"},
                {"type": "done"},
            ):
                await callback(event)

    monkeypatch.setattr(mcp_server, "AskOrchestrator", _Run)
    async with _connected(f"{base_url}?share=full") as session:
        result = await session.call_tool("ask", {"query": QUESTION})
        assert not result.isError
        [record] = await _records()
    assert record.tool_called == "ask"
    assert record.natural_language_question == QUESTION
    assert record.result_status == "no_data"
    assert [p["name"] for p in record.geography_referenced] == ["Leeds"]
