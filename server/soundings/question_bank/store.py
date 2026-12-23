"""Read questions from the database and record what matters to people."""

import asyncio
import hashlib
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.capture.tool_inputs import FINE_PLACE_TYPES
from soundings.question_bank.grouping import BankedQuestion, QuestionGroup, group_questions

# The most recent questions considered. Bounds the work done per request.
MAX_QUESTIONS = 5000

# The test for a question being public. Matches the published snapshots.
_PUBLIC_QUESTION = (
    "consent_version IS NOT NULL AND capture_level = 'full' AND review_status = 'cleared' "
    "AND natural_language_question IS NOT NULL AND btrim(natural_language_question) <> ''"
)


def supporter_key(supporter: UUID) -> str:
    """Store a digest, so a leaked table can't be used to act as a supporter."""
    return hashlib.sha256(supporter.bytes).hexdigest()


async def load_groups(engine: AsyncEngine) -> list[QuestionGroup]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT q.id, q.timestamp, q.session_id, q.natural_language_question, "  # noqa: S608
                    "q.geography_referenced, q.indicators_returned, q.result_status, "
                    "ARRAY(SELECT s.supporter FROM corpus.question_support s "
                    "      WHERE s.question_record_id = q.id) AS supporters "
                    f"FROM corpus.question_record q WHERE {_PUBLIC_QUESTION} "
                    "ORDER BY q.timestamp DESC, q.id DESC LIMIT :limit"
                ),
                {"limit": MAX_QUESTIONS},
            )
        ).all()
        names = (
            await conn.execute(
                text("SELECT DISTINCT name FROM geography.place WHERE NOT type = ANY(:fine)"),
                {"fine": sorted({*FINE_PLACE_TYPES, "ward24"})},
            )
        ).scalars()
        place_names = [name for name in names if name]
    questions = [
        BankedQuestion(
            id=row.id,
            asked_at=row.timestamp,
            asker=str(row.session_id),
            text=row.natural_language_question.strip(),
            places=_place_names(row.geography_referenced),
            indicators=tuple(row.indicators_returned or ()),
            status=row.result_status,
            supporters=frozenset(row.supporters),
        )
        for row in rows
    ]
    return await asyncio.to_thread(group_questions, questions, place_names=place_names)


def _place_names(referenced: object) -> tuple[str, ...]:
    if not isinstance(referenced, list):
        return ()
    return tuple(
        dict.fromkeys(p["name"] for p in referenced if isinstance(p, dict) and p.get("name"))
    )


async def add_support(engine: AsyncEngine, question_id: UUID, supporter: UUID) -> bool:
    """Record that a question matters to someone. False if it isn't public."""
    async with engine.begin() as conn:
        found = (
            await conn.execute(
                text(f"SELECT 1 FROM corpus.question_record WHERE id = :id AND {_PUBLIC_QUESTION}"),  # noqa: S608
                {"id": question_id},
            )
        ).first()
        if found is None:
            return False
        await conn.execute(
            text(
                "INSERT INTO corpus.question_support (question_record_id, supporter) "
                "VALUES (:id, :supporter) ON CONFLICT DO NOTHING"
            ),
            {"id": question_id, "supporter": supporter_key(supporter)},
        )
    return True


async def remove_support(engine: AsyncEngine, question_id: UUID, supporter: UUID) -> None:
    """Withdraw support from every question grouped with this one."""
    groups = await load_groups(engine)
    group = next((g for g in groups if any(q.id == question_id for q in g.members)), None)
    ids = [q.id for q in group.members] if group else [question_id]
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "DELETE FROM corpus.question_support "
                "WHERE supporter = :supporter AND question_record_id = ANY(:ids)"
            ),
            {"supporter": supporter_key(supporter), "ids": ids},
        )
