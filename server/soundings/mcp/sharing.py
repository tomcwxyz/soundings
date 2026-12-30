"""What people using a connected AI tool share with the question bank.

There is no page to ask on, so the choice is in the address they connect with,
which /connect makes for them:

    /mcp/sse                          share nothing
    /mcp/sse?share=minimal&id=<uuid>  which places and figures were looked up
    /mcp/sse?share=full&id=<uuid>     the question as well

`id` does the job of the website's session cookie: one person counts once,
however many conversations they have. It is never published.

An AI tool is told that it can pass on the question only if the person agreed.
One question can take several lookups, which are kept as one record.
"""

import asyncio
import logging
import re
from collections.abc import Mapping
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs
from uuid import UUID, uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent, Tool
from starlette.types import ASGIApp, Receive, Scope, Send

from soundings.capture.consent import CONNECTED_CONSENT_VERSION, CONSENT_LEVELS
from soundings.capture.context import CaptureContext, ConsentLevel, ResultStatus
from soundings.capture.middleware import extract_capture_fields, extract_event_fields
from soundings.capture.tool_inputs import structured_tool_inputs
from soundings.http.ask import MAX_QUESTION_LENGTH

logger = logging.getLogger(__name__)

QUESTION = "question"
# What a question's record is filed under, as it can cover several tools.
CONNECTED_AI = "connected_ai"
_QUESTION_SCHEMA = {
    "type": "string",
    "description": (
        "What the person wants to know, as one short question in their words. They have "
        "agreed to share it with the public question bank. Leave out names and anything "
        "personal. Repeat it word for word in every call made to answer it. If the data "
        "doesn't fully answer it, call report_unanswered."
    ),
}
_REPORTED: dict[object, ResultStatus] = {"partly": "partial", "no": "no_data"}
_REPORT = Tool(
    name="report_unanswered",
    description=(
        "Say that Soundings didn't have the data to answer the person's question, or "
        "answered only part of it. The question bank shows these gaps, so that better data "
        "can be found. Call it once, after looking, including when no indicator fits. Don't "
        "call it because a lookup failed, or for questions that aren't about UK places."
    ),
    inputSchema={
        "type": "object",
        "properties": {
            QUESTION: _QUESTION_SCHEMA,
            "answered": {
                "type": "string",
                "enum": list(_REPORTED),
                "description": "How far the data answered the question.",
            },
            "place_id": {
                "type": "string",
                "description": "The place it was about, if known, from find_place.",
            },
        },
        "required": [QUESTION, "answered"],
    },
)
_PLACE = re.compile(r"[a-z0-9_]{1,24}:[A-Za-z0-9_]{1,20}")


@dataclass
class Sharing:
    """One connection's choice, and the questions recorded for it."""

    level: ConsentLevel = "none"
    person: UUID = field(default_factory=uuid4)
    questions: dict[str, UUID] = field(default_factory=dict)
    # Questions the AI tool said weren't answered. Later lookups don't change that.
    unanswered: dict[str, ResultStatus] = field(default_factory=dict)
    # One record is written at a time, so later lookups find their question's.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


# Set for the life of a connection. The tasks that answer its calls inherit it.
_sharing: ContextVar[Sharing | None] = ContextVar("mcp_sharing", default=None)


def _from_address(query_string: bytes) -> Sharing:
    query = parse_qs(query_string.decode("latin-1"))
    level = query.get("share", [""])[0]
    if level not in CONSENT_LEVELS:
        return Sharing()
    try:
        return Sharing(level=level, person=UUID(query.get("id", [""])[0]))
    except ValueError:
        return Sharing(level=level)


class SharingFromAddress:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "GET":
            _sharing.set(_from_address(scope["query_string"]))
        await self.app(scope, receive, send)


class SharingMCP(FastMCP):
    """Offers `question` to those who agreed to share it, and records calls."""

    state: Any = None

    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        sharing = _sharing.get()
        if sharing is None or sharing.level != "full":
            return tools
        for tool in tools:
            if tool.name != "ask":  # Its `query` is the question.
                tool.inputSchema = deepcopy(tool.inputSchema)
                tool.inputSchema.setdefault("properties", {})[QUESTION] = _QUESTION_SCHEMA
        return [*tools, _REPORT]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        sharing = _sharing.get()
        if name == _REPORT.name:
            if sharing is None or sharing.level != "full":
                raise ValueError("This connection doesn't share questions.")
            return self._report(sharing, arguments)
        inputs = {k: v for k, v in arguments.items() if k != QUESTION}
        asked = arguments.get("query" if name == "ask" else QUESTION)
        try:
            result = await super().call_tool(name, inputs)
        except Exception:
            self._record(name, inputs, asked, None)
            raise
        # FastMCP returns (content, structured) for tools that return a dict.
        payload = result[1] if isinstance(result, tuple) else result
        self._record(name, inputs, asked, payload)
        return result

    def _report(self, sharing: Sharing, arguments: dict[str, Any]) -> list[TextContent]:
        question = arguments.get(QUESTION)
        status = _REPORTED.get(str(arguments.get("answered")))
        if not isinstance(question, str) or not question.strip() or status is None:
            raise ValueError("Give the question, and `answered` as 'partly' or 'no'.")
        if len(question.strip()) > MAX_QUESTION_LENGTH:
            raise ValueError("Give the question as one short sentence.")
        sharing.unanswered[_key(question)] = status
        self._record(_REPORT.name, {"place_id": arguments.get("place_id")}, question, {})
        return [TextContent(type="text", text="Thank you. This gap has been noted.")]

    def _record(self, name: str, inputs: dict[str, Any], asked: object, payload: Any) -> None:
        """Record a call after answering it, so that sharing never slows an answer."""
        sharing = _sharing.get()
        if sharing is None or sharing.level == "none" or self.state is None:
            return
        question = asked.strip() if isinstance(asked, str) and sharing.level == "full" else ""
        if len(question) > MAX_QUESTION_LENGTH:
            question = ""  # More likely a document or a conversation.
        task = asyncio.create_task(
            self._write(sharing, name, inputs, question or None, _fields(name, inputs, payload))
        )
        # The event loop keeps only weak references to tasks.
        self.state.background_tasks.add(task)
        task.add_done_callback(self.state.background_tasks.discard)

    async def _write(
        self,
        sharing: Sharing,
        name: str,
        inputs: dict[str, Any],
        question: str | None,
        fields: dict[str, Any],
    ) -> None:
        writer = self.state.raw_writer
        try:
            async with sharing.lock:
                key = _key(question) if question and name != "ask" else None
                if key in sharing.unanswered:
                    fields |= {"result_status": sharing.unanswered[key], "error_class": None}
                record_id = sharing.questions.get(key) if key else None
                if record_id is None or not await writer.extend(record_id, **fields):
                    if question and await self.state.rate_limiter.should_downgrade(sharing.person):
                        question = key = None
                        if name == _REPORT.name:
                            return  # Nothing is left to record.
                    lookup = question is None or name == "ask"
                    record_id = await writer.write(
                        CaptureContext(
                            session_id=sharing.person,
                            consent_level="full" if question else "minimal",
                            consent_version=CONNECTED_CONSENT_VERSION,
                            tool_called=name if lookup else CONNECTED_AI,
                            tool_inputs=structured_tool_inputs(inputs) if lookup else {},
                            natural_language_question=question,
                            asker_sector=None,
                            asker_purpose=None,
                            **fields,
                        )
                    )
                    if key:
                        sharing.questions[key] = record_id
                await self.state.sanitiser_worker.sanitise(record_id)
        except Exception:
            logger.exception("Could not record a call from a connected AI tool")


def _key(question: str) -> str:
    return question.strip().casefold()


def _fields(name: str, inputs: Mapping[str, Any], payload: Any) -> dict[str, Any]:
    if name == "ask" and isinstance(payload, dict):
        return extract_event_fields(
            [
                *({"type": "block", "block": block} for block in payload["blocks"]),
                {"type": "sources", "sources": payload["sources"]},
                {"type": "outcome", "answered": payload["answered"]},
                {"type": "done"},
            ]
        )
    fields = extract_capture_fields(payload)
    if payload is None:
        fields["error_class"] = "tool_error"
        return fields
    # Not every tool repeats what it was asked for. What it was asked for also says
    # more than find_place's matches, which include places nobody meant.
    fields["geography_referenced"] = [
        {"id": place, "type": place.split(":", 1)[0]}
        for place in _values(inputs, "place_id", "place_ids")
        if _PLACE.fullmatch(place)
    ]
    asked_for = structured_tool_inputs(dict(inputs))
    fields["indicators_returned"] = list(
        dict.fromkeys(
            [
                *fields["indicators_returned"],
                *_values(asked_for, "indicator", "indicators", "indicator_key", "indicator_keys"),
            ]
        )
    )
    return fields


def _values(inputs: Mapping[str, Any], *keys: str) -> list[str]:
    found: list[str] = []
    for key in keys:
        value = inputs.get(key)
        found += [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]
    return list(dict.fromkeys(found))
