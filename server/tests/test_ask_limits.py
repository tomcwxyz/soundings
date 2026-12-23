"""Ask costs money per question, so it is limited per visitor and per day."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import Request
from sqlalchemy import text

from soundings.ask import orchestrator as ask_module
from soundings.ask.limits import (
    RESERVED_USD,
    AskLimitError,
    AskLimits,
    turn_cost_usd,
    visitor_address,
)
from soundings.ask.orchestrator import AskOrchestrator
from soundings.cache.answer_cache import CachedAnswer
from soundings.db.engine import get_engine


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest_asyncio.fixture
async def clean_spend() -> AsyncIterator[None]:
    async with get_engine().begin() as conn:
        await conn.execute(text("DELETE FROM cache.ask_spend"))
    yield


def _limits(clock: _Clock | None = None, **overrides: Any) -> AskLimits:
    options: dict[str, Any] = {"per_hour": 2, "per_day": 3, "daily_usd": 5.0}
    options.update(overrides)
    return AskLimits(get_engine(), now=clock or _Clock(), **options)


async def _ask(limits: AskLimits, visitor: str | None = "198.51.100.1") -> None:
    await limits.start(visitor)
    limits.finish()


# ── Cost ────────────────────────────────────────────────────────────────


def _usage(**tokens: int) -> SimpleNamespace:
    return SimpleNamespace(**tokens)


def test_cost_counts_every_kind_of_token() -> None:
    million = 1_000_000
    price = lambda **t: turn_cost_usd("claude-sonnet-5", _usage(**t))  # noqa: E731
    assert price(input_tokens=million) == pytest.approx(2.0)
    assert price(output_tokens=million) == pytest.approx(10.0)
    assert price(cache_creation_input_tokens=million) == pytest.approx(2.5)
    assert price(cache_read_input_tokens=million) == pytest.approx(0.2)


def test_an_unknown_model_is_costed_at_the_highest_price() -> None:
    usage = _usage(input_tokens=1000, output_tokens=1000)
    assert turn_cost_usd("claude-new-model", usage) >= turn_cost_usd("claude-opus-4-8", usage)


# ── Visitor ─────────────────────────────────────────────────────────────


def _request(headers: dict[str, str], peer: str = "172.18.0.5") -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (peer, 1)})


def test_visitor_comes_from_the_configured_header() -> None:
    request = _request({"CF-Connecting-IP": "8.8.8.8", "X-Forwarded-For": "1.1.1.1"})
    assert visitor_address(request, "CF-Connecting-IP") == "8.8.8.8"
    assert visitor_address(request, "") == "1.1.1.1"


def test_only_the_last_forwarded_address_is_trusted() -> None:
    """Anything before it was sent by the visitor, who could make it up."""
    assert visitor_address(_request({"X-Forwarded-For": "9.9.9.9, 1.1.1.1"}), "") == "1.1.1.1"


def test_an_internal_address_does_not_identify_a_visitor() -> None:
    """Behind an unconfigured tunnel everyone shares one; don't lock them all out."""
    assert visitor_address(_request({"X-Forwarded-For": "172.18.0.1"}), "") is None
    assert visitor_address(_request({}), "CF-Connecting-IP") is None
    assert visitor_address(_request({"X-Forwarded-For": "nonsense"}), "") is None


def test_one_ipv6_household_counts_once() -> None:
    a = visitor_address(_request({}, peer="2a00:1450:4009:81f::1"), "")
    b = visitor_address(_request({}, peer="2a00:1450:4009:81f:ffff::2"), "")
    assert a is not None and a == b


# ── Limits ──────────────────────────────────────────────────────────────


@pytest.mark.integration
async def test_hourly_and_daily_visitor_limits(clean_spend: None) -> None:
    clock = _Clock()
    limits = _limits(clock)
    await _ask(limits)
    clock.now += timedelta(minutes=40)
    await _ask(limits)
    with pytest.raises(AskLimitError, match="20 minutes") as hourly:
        await _ask(limits)
    assert hourly.value.code == "visitor_limit"
    await _ask(limits, "198.51.100.2")  # someone else is unaffected

    clock.now += timedelta(minutes=21)
    await _ask(limits)
    clock.now += timedelta(hours=2)
    with pytest.raises(AskLimitError, match="21 hours"):
        await _ask(limits)
    clock.now += timedelta(hours=22)
    await _ask(limits)


@pytest.mark.integration
async def test_unidentified_visitors_only_meet_the_daily_budget(clean_spend: None) -> None:
    limits = _limits()
    for _ in range(5):
        await _ask(limits, None)
    await limits.record(5.0)
    with pytest.raises(AskLimitError):
        await _ask(limits, None)


@pytest.mark.integration
async def test_daily_budget_survives_a_restart_and_resets_next_day(clean_spend: None) -> None:
    clock = _Clock()
    await _limits(clock).record(3.0)
    await _limits(clock).record(2.0)
    restarted = _limits(clock)
    with pytest.raises(AskLimitError, match="tomorrow") as reached:
        await _ask(restarted)
    assert reached.value.code == "daily_budget"
    clock.now += timedelta(days=1)
    await _ask(restarted)


@pytest.mark.integration
async def test_refused_questions_do_not_use_up_the_visitors_allowance(clean_spend: None) -> None:
    clock = _Clock()
    limits = _limits(clock)
    await limits.record(5.0)
    for _ in range(4):
        with pytest.raises(AskLimitError, match="tomorrow"):
            await _ask(limits)


@pytest.mark.integration
async def test_questions_in_progress_hold_part_of_the_budget(clean_spend: None) -> None:
    limits = _limits(daily_usd=RESERVED_USD * 2)
    results = await asyncio.gather(*(limits.start(None) for _ in range(5)), return_exceptions=True)
    assert sum(r is None for r in results) == 2
    limits.finish()
    await limits.start(None)


@pytest.mark.integration
async def test_owner_is_alerted_once_a_day(clean_spend: None) -> None:
    alert = MagicMock()
    limits = _limits(alert=alert)
    await limits.record(5.0)
    for _ in range(3):
        with pytest.raises(AskLimitError):
            await _ask(limits)
    await asyncio.sleep(0.05)
    alert.assert_called_once()


# ── In the Ask loop ─────────────────────────────────────────────────────


def _orchestrator(limits: Any, cache: Any = None) -> AskOrchestrator:
    dispatcher = MagicMock(sources=[])
    dispatcher.tool_specs.return_value = []
    prompt = MagicMock(place_id=None)
    prompt.build.return_value = "prompt"
    return AskOrchestrator(
        dispatcher=dispatcher,
        prompt_builder=prompt,
        api_key="k",
        model="claude-sonnet-5",
        answer_cache=cache,
        limits=limits,
        visitor="198.51.100.1",
    )


def _client(create: Any) -> Any:
    return patch.object(
        ask_module,
        "get_anthropic_client",
        return_value=SimpleNamespace(messages=SimpleNamespace(create=create)),
    )


def _response(**_: Any) -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text="Hello")],
        stop_reason="end_turn",
        usage=_usage(input_tokens=1000, output_tokens=1000),
    )


async def test_each_model_turn_is_recorded() -> None:
    limits = MagicMock(start=AsyncMock(), record=AsyncMock())
    with _client(_response):
        assert await _orchestrator(limits).run("Hi", lambda e: None) is not None
    limits.start.assert_awaited_once_with("198.51.100.1")
    assert limits.record.await_args.args[0] == pytest.approx(0.012)
    limits.finish.assert_called_once()


async def test_a_refused_question_never_reaches_the_model() -> None:
    refusal = AskLimitError("daily_budget", "Back tomorrow.")
    limits = MagicMock(start=AsyncMock(side_effect=refusal), record=AsyncMock())
    create = MagicMock()
    events: list[dict[str, Any]] = []
    with _client(create):
        assert await _orchestrator(limits).run("Hi", events.append) is None
    assert events == [{"type": "error", "code": "daily_budget", "message": "Back tomorrow."}]
    create.assert_not_called()
    limits.finish.assert_not_called()


async def test_if_the_budget_cannot_be_read_nothing_is_spent() -> None:
    limits = MagicMock(start=AsyncMock(side_effect=RuntimeError("db password=secret")))
    create = MagicMock()
    events: list[dict[str, Any]] = []
    with _client(create):
        assert await _orchestrator(limits).run("Hi", events.append) is None
    create.assert_not_called()
    assert [e["type"] for e in events] == ["error"]
    assert "secret" not in events[0]["message"]


async def test_saved_answers_are_free() -> None:
    limits = MagicMock(start=AsyncMock())
    cache = MagicMock(get=AsyncMock(return_value=CachedAnswer([{"type": "done"}], [])))
    await _orchestrator(limits, cache).run("Hi", lambda e: None)
    limits.start.assert_not_awaited()


async def test_a_turn_that_outlives_the_timeout_is_still_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The model call can't be cancelled once sent, and it is still billed."""
    import time

    def slow(**_: Any) -> SimpleNamespace:
        time.sleep(0.2)
        return _response()

    monkeypatch.setattr(ask_module, "REQUEST_TIMEOUT_SECONDS", 0.05)
    limits = MagicMock(start=AsyncMock(), record=AsyncMock())
    with _client(slow):
        assert await _orchestrator(limits).run("Hi", lambda e: None) is None
        limits.record.assert_not_awaited()
        await asyncio.sleep(0.4)
    limits.record.assert_awaited_once()
