"""Limits on Ask, because each new question costs money.

Two limits apply: questions per visitor, and spending per day. Saved answers
are free and count towards neither.

Visitor addresses are only held in memory, so they are never stored but the
visitor limits restart with the server. Spending is stored. Like the
conversation store, this assumes one server process.
"""

import asyncio
import ipaddress
import logging
import math
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)

# Held for each question in progress, as its cost isn't known until it ends.
# The November 2026 evaluation averaged $0.15 a question.
RESERVED_USD = 0.25

# US dollars per million tokens: (input, output). First-party API prices,
# December 2026. Writing to the prompt cache costs 1.25x input; reading, 0.1x.
_PRICES = {
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5-6": (4.0, 20.0),
}
# For a model not listed, assume the dearest rather than undercount.
_HIGHEST_PRICE = (10.0, 50.0)


def turn_cost_usd(model: str, usage: Any) -> float:
    """What one model response cost, from the usage it reports."""

    def tokens(name: str) -> int:
        return getattr(usage, name, None) or 0

    input_price, output_price = _PRICES.get(model, _HIGHEST_PRICE)
    input_tokens = (
        tokens("input_tokens")
        + tokens("cache_creation_input_tokens") * 1.25
        + tokens("cache_read_input_tokens") * 0.1
    )
    return (input_tokens * input_price + tokens("output_tokens") * output_price) / 1_000_000


def visitor_address(request: Request, header: str) -> str | None:
    """The visitor's public address, or None if it can't be told.

    `header` names the one a trusted proxy sets, e.g. "CF-Connecting-IP". With
    none configured, use the address our own proxy saw. That is internal behind
    a tunnel, where everybody shares it, so it can't be used to limit anyone.
    """
    if header:
        raw = request.headers.get(header, "")
    else:
        peer = request.client.host if request.client else ""
        raw = request.headers.get("x-forwarded-for", peer)
    try:
        # Visitors can put anything in earlier entries; the proxy adds the last.
        address = ipaddress.ip_address(raw.split(",")[-1].strip())
    except ValueError:
        return None
    if not address.is_global:
        return None
    if address.version == 6:
        # One household or office gets a whole /64.
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


class AskLimitError(Exception):
    """Carries a message written for the person asking."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AskLimits:
    def __init__(
        self,
        engine: AsyncEngine,
        *,
        per_hour: int,
        per_day: int,
        daily_usd: float,
        alert: Callable[..., None] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._engine = engine
        self._per_hour = per_hour
        self._per_day = per_day
        self._daily_usd = daily_usd
        self._alert = alert
        self._now = now
        self._asked: defaultdict[str, list[datetime]] = defaultdict(list)
        self._in_progress = 0
        self._alerted_on: date | None = None
        self._lock = asyncio.Lock()
        self._alert_tasks: set[asyncio.Task[None]] = set()

    async def start(self, visitor: str | None) -> None:
        """Admit a question or raise AskLimitError. Pair with `finish`."""
        async with self._lock:
            now = self._now()
            self._forget_old(now)
            if visitor is None:
                logger.warning(
                    "ask_visitor_unknown: only the daily budget applies. "
                    "Check SOUNDINGS_CLIENT_IP_HEADER if this is a public site."
                )
            else:
                self._check_visitor(visitor, now)

            held = self._in_progress * RESERVED_USD
            if await self._spent(now.date()) + held >= self._daily_usd:
                self._alert_owner(now.date())
                raise AskLimitError(
                    "daily_budget",
                    "Ask has reached its limit for today and will be back tomorrow. "
                    "You can still explore places and compare them.",
                )
            if visitor is not None:
                self._asked[visitor].append(now)
            self._in_progress += 1

    def finish(self) -> None:
        self._in_progress -= 1

    async def record(self, cost_usd: float) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO cache.ask_spend (day, spent_usd) VALUES (:day, :cost) "
                    "ON CONFLICT (day) DO UPDATE "
                    "SET spent_usd = cache.ask_spend.spent_usd + EXCLUDED.spent_usd"
                ),
                {"day": self._now().date(), "cost": cost_usd},
            )

    async def _spent(self, day: date) -> float:
        async with self._engine.connect() as conn:
            spent = await conn.scalar(
                text("SELECT spent_usd FROM cache.ask_spend WHERE day = :day"), {"day": day}
            )
        return spent or 0.0

    def _forget_old(self, now: datetime) -> None:
        for visitor, times in list(self._asked.items()):
            recent = [t for t in times if now - t < DAY]
            if recent:
                self._asked[visitor] = recent
            else:
                del self._asked[visitor]

    def _check_visitor(self, visitor: str, now: datetime) -> None:
        times = self._asked.get(visitor, [])
        for limit, window in ((self._per_day, DAY), (self._per_hour, HOUR)):
            recent = [t for t in times if now - t < window]
            if len(recent) >= limit:
                # A limit of 0 has no earlier question to wait for.
                wait = recent[-limit] + window - now if limit else window
                raise AskLimitError(
                    "visitor_limit",
                    "You've reached the limit for new questions. "
                    f"Please try again in about {_duration(wait)}.",
                )

    def _alert_owner(self, day: date) -> None:
        if self._alert is None or self._alerted_on == day:
            return
        self._alerted_on = day
        task = asyncio.create_task(
            asyncio.to_thread(
                self._alert,
                "Ask reached its daily budget",
                f"Ask is paused until midnight UTC. The daily budget is ${self._daily_usd:.2f} "
                "(SOUNDINGS_ASK_DAILY_BUDGET_USD).",
                source="ask.limits",
            )
        )
        self._alert_tasks.add(task)
        task.add_done_callback(self._alert_tasks.discard)


def _duration(wait: timedelta) -> str:
    minutes = math.ceil(wait.total_seconds() / 60)
    if minutes < 60:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    hours = round(minutes / 60)
    return f"{hours} hour{'' if hours == 1 else 's'}"
