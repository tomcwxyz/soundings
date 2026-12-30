"""RawRecordWriter — synchronous two-row write into corpus.{question,raw}.

Both rows land in the same DB transaction as the tool's response. The
schema FK `raw_record.id → question_record.id` (set in Phase 0 migration
0004) is satisfied by writing the question_record stub first and the
raw_record second under the same UUID.

The sanitiser (Task 16) later picks up the raw_record and updates the
matching question_record with sanitised fields. See ADR-0003 (Task 18)
for why the FK runs in that direction despite the design saying
"raw first".

If `consent_level == "none"`, this writer is a no-op.
"""

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.capture.context import CaptureContext, ResultStatus


class RawRecordWriter:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def write(self, ctx: CaptureContext) -> uuid.UUID | None:
        """Returns the new record_id, or None if the write was skipped."""
        if ctx.consent_level == "none" or ctx.session_id is None:
            return None

        record_id = uuid.uuid4()
        timestamp = datetime.now(tz=UTC)

        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO corpus.question_record ("
                    "id, timestamp, session_id, consent_version, capture_level, "
                    "tool_called, tool_inputs_redacted, geography_referenced, "
                    "indicators_returned, sources_used, result_status, error_class, "
                    "gap_signals"
                    ") VALUES ("
                    ":id, :ts, :sid, :cv, :cl, "
                    ":tool, '{}'::jsonb, '{}'::jsonb, "
                    ":ind, :srcs, :status, :err, "
                    "ARRAY[]::varchar[]"
                    ")"
                ),
                {
                    "id": record_id,
                    "ts": timestamp,
                    "sid": ctx.session_id,
                    "cv": ctx.consent_version,
                    "cl": ctx.consent_level,
                    "tool": ctx.tool_called,
                    "ind": ctx.indicators_returned,
                    "srcs": ctx.sources_used,
                    "status": ctx.result_status,
                    "err": ctx.error_class,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO corpus.raw_record (id, raw_payload, created_at) "
                    "VALUES (:id, CAST(:payload AS JSONB), :ts)"
                ),
                {
                    "id": record_id,
                    "ts": timestamp,
                    "payload": _build_raw_payload(ctx),
                },
            )
        return record_id

    async def extend(
        self,
        record_id: uuid.UUID,
        *,
        result_status: ResultStatus,
        error_class: str | None,
        indicators_returned: list[str],
        sources_used: list[str],
        geography_referenced: list[dict[str, str]],
    ) -> bool:
        """Add another lookup made for the same question. False if it can't be.

        Sanitise the record again afterwards, which publishes the added places.
        """
        async with self._engine.begin() as conn:
            payload = await conn.scalar(
                text("SELECT raw_payload FROM corpus.raw_record WHERE id = :id FOR UPDATE"),
                {"id": record_id},
            )
            if payload is None:  # Past its retention period.
                return False
            places = [*payload["geography_referenced"], *geography_referenced]
            payload["geography_referenced"] = list({p["id"]: p for p in places}.values())
            await conn.execute(
                text(
                    "UPDATE corpus.raw_record SET raw_payload = CAST(:payload AS JSONB) "
                    "WHERE id = :id"
                ),
                {"id": record_id, "payload": json.dumps(payload)},
            )
            record = (
                await conn.execute(
                    text(
                        "SELECT indicators_returned, sources_used, result_status, error_class "
                        "FROM corpus.question_record WHERE id = :id"
                    ),
                    {"id": record_id},
                )
            ).one()
            # One lookup that worked is enough: AI tools often need a second try.
            failed = result_status == "error"
            await conn.execute(
                text(
                    "UPDATE corpus.question_record SET indicators_returned = :ind, "
                    "sources_used = :srcs, result_status = :status, error_class = :err "
                    "WHERE id = :id"
                ),
                {
                    "id": record_id,
                    "ind": list(dict.fromkeys([*record.indicators_returned, *indicators_returned])),
                    "srcs": list(dict.fromkeys([*record.sources_used, *sources_used])),
                    "status": record.result_status if failed else result_status,
                    "err": record.error_class if failed else error_class,
                },
            )
        return True


def _build_raw_payload(ctx: CaptureContext) -> str:
    return json.dumps(
        {
            "capture_level": ctx.consent_level,
            "tool_inputs": ctx.tool_inputs,
            "natural_language_question": ctx.natural_language_question,
            "asker_sector": ctx.asker_sector,
            "asker_purpose": ctx.asker_purpose,
            "geography_referenced": ctx.geography_referenced,
        }
    )
