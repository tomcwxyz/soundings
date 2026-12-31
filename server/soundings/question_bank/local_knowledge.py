"""What local organisations have said about topics the data doesn't cover."""

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.contracts.observation import ObservationRecord
from soundings.question_bank.topics import TopicGap

_SQL = """
    WITH ranked AS (
        SELECT o.*, org.name AS organisation_name, p.name AS place_name,
               COUNT(*) OVER (PARTITION BY o.theme) AS total,
               ROW_NUMBER() OVER (
                   PARTITION BY o.theme
                   ORDER BY EXISTS (
                       SELECT 1
                       FROM unnest(CAST(:themes AS text[]), CAST(:places AS text[]))
                            AS asked(theme, place)
                       WHERE asked.theme = o.theme AND asked.place = p.name
                   ) DESC, o.submitted_at DESC, o.id
               ) AS position
        FROM data.observation o
        JOIN data.organisation org ON org.id = o.organisation_id
        JOIN geography.place p ON p.id = o.place_id
        WHERE o.theme = ANY(:topics)
    )
    SELECT * FROM ranked WHERE position <= :limit ORDER BY theme, position
"""


@dataclass
class LocalKnowledge:
    total: int = 0
    observations: list[ObservationRecord] = field(default_factory=list)


async def load_local_knowledge(
    engine: AsyncEngine, gaps: Iterable[TopicGap], *, limit: int
) -> dict[str, LocalKnowledge]:
    """Observations by topic: places people asked about first, then the newest."""
    gaps = list(gaps)
    asked = [(gap.key, place) for gap in gaps for place in sorted(gap.places)]
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(_SQL),
                {
                    "topics": [gap.key for gap in gaps],
                    "themes": [theme for theme, _ in asked],
                    "places": [place for _, place in asked],
                    "limit": limit,
                },
            )
        ).mappings()
        found: dict[str, LocalKnowledge] = {}
        for row in rows:
            topic = found.setdefault(row["theme"], LocalKnowledge(total=row["total"]))
            topic.observations.append(ObservationRecord.model_validate(dict(row)))
    return found
