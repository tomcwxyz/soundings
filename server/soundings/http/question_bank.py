"""The public question bank.

GET    /v1/question-bank/questions     — similar questions grouped and ranked
GET    /v1/question-bank/unanswered    — questions the data couldn't answer, by topic
POST   /v1/question-bank/{id}/support  — "this matters to us too"
DELETE /v1/question-bank/{id}/support  — withdraw that
GET    /v1/question-bank/recent        — individual cleared records, newest first
GET    /v1/question-bank/manifest      — provenance of the latest snapshot
GET    /v1/question-bank/files/{name}  — a file from that snapshot

Only records that would be published are returned: consent given and
`review_status = 'cleared'`. The read-only routes that existed under
`/v1/corpus`, its name before December 2026, still work there.
"""

import json
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text

from soundings.contracts.observation import ObservationRecord
from soundings.question_bank.grouping import QuestionGroup, View, rank_groups
from soundings.question_bank.local_knowledge import LocalKnowledge, load_local_knowledge
from soundings.question_bank.store import (
    add_support,
    load_groups,
    remove_support,
    supporter_key,
)
from soundings.question_bank.topics import gaps_by_topic
from soundings.seed.themes import THEMES

router = APIRouter(prefix="/v1/question-bank", tags=["question bank"])
# Routes registered on this router are served under the old name as well.
_published = APIRouter()

# Observations shown with each topic. /observations has the rest.
_OBSERVATIONS_PER_TOPIC = 3
_THEME_KEYS = frozenset(key for key, _, _ in THEMES)

SUPPORTER_COOKIE = "soundings_supporter"
_SUPPORTER_MAX_AGE = 60 * 60 * 24 * 365

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_CORPUS_DIR = _REPO_ROOT / "corpus"


class RankedQuestion(BaseModel):
    id: UUID
    question: str
    people: int
    people_unanswered: int
    supporters: int
    supported_by_you: bool
    places: list[str]
    place_count: int
    indicators: list[str]
    last_asked: str
    similar: list[str]


class RankedQuestions(BaseModel):
    view: View
    total: int
    questions: list[RankedQuestion]


class UnansweredTopic(BaseModel):
    key: str
    label: str
    people: int
    places: int
    total: int
    questions: list[RankedQuestion]
    # What local organisations have said. They can write about a topic only if it is
    # one of the observation themes.
    accepts_observations: bool
    observations: list[ObservationRecord]
    observations_total: int


class UnansweredTopics(BaseModel):
    topics: list[UnansweredTopic]


def _supporter(request: Request) -> UUID | None:
    try:
        return UUID(request.cookies.get(SUPPORTER_COOKIE, ""))
    except ValueError:
        return None


def _ranked(group: QuestionGroup, you: str | None) -> RankedQuestion:
    example = group.example
    # Other wordings, newest first, without repeating the example.
    wordings = {q.text.casefold(): q.text for q in sorted(group.members, key=lambda q: q.asked_at)}
    wordings.pop(example.text.casefold(), None)
    return RankedQuestion(
        id=example.id,
        question=example.text,
        people=group.people,
        people_unanswered=group.people_unanswered,
        supporters=len(group.supporters),
        supported_by_you=you in group.supporters,
        places=group.places[:5],
        place_count=len(group.places),
        indicators=group.indicators[:5],
        last_asked=group.last_asked.isoformat(),
        similar=list(wordings.values())[::-1][:3],
    )


@router.get("/questions", response_model=RankedQuestions)
async def ranked_questions(
    request: Request,
    view: View = "common",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> RankedQuestions:
    ranked = rank_groups(await load_groups(request.app.state.engine), view)
    supporter = _supporter(request)
    you = supporter_key(supporter) if supporter else None
    return RankedQuestions(
        view=view, total=len(ranked), questions=[_ranked(g, you) for g in ranked[:limit]]
    )


@router.get("/unanswered", response_model=UnansweredTopics)
async def unanswered_by_topic(
    request: Request,
    topic: str | None = None,
    per_topic: Annotated[int, Query(ge=1, le=100)] = 25,
) -> UnansweredTopics:
    ranked = rank_groups(await load_groups(request.app.state.engine), "unanswered")
    supporter = _supporter(request)
    you = supporter_key(supporter) if supporter else None
    gaps = [gap for gap in gaps_by_topic(ranked) if topic is None or gap.key == topic]
    local = await load_local_knowledge(
        request.app.state.engine, gaps, limit=_OBSERVATIONS_PER_TOPIC
    )
    nothing = LocalKnowledge()
    return UnansweredTopics(
        topics=[
            UnansweredTopic(
                key=gap.key,
                label=gap.label,
                people=gap.people,
                places=len(gap.places),
                total=len(gap.groups),
                questions=[_ranked(g, you) for g in gap.groups[:per_topic]],
                accepts_observations=gap.key in _THEME_KEYS,
                observations=local.get(gap.key, nothing).observations,
                observations_total=local.get(gap.key, nothing).total,
            )
            for gap in gaps
        ]
    )


@router.post("/{question_id}/support", status_code=204)
async def support_question(question_id: UUID, request: Request, response: Response) -> None:
    supporter = _supporter(request) or uuid4()
    if not await add_support(request.app.state.engine, question_id, supporter):
        raise HTTPException(status_code=404, detail="question not found")
    response.set_cookie(
        SUPPORTER_COOKIE,
        str(supporter),
        max_age=_SUPPORTER_MAX_AGE,
        samesite="lax",
        path="/",
        httponly=True,
    )


@router.delete("/{question_id}/support", status_code=204)
async def withdraw_support(question_id: UUID, request: Request) -> None:
    if supporter := _supporter(request):
        await remove_support(request.app.state.engine, question_id, supporter)


@_published.get("/recent")
async def recent_questions(
    request: Request,
    limit: int = 50,
) -> dict[str, object]:
    engine = request.app.state.engine
    # Clamp limit to a sane range
    limit = max(1, min(limit, 200))
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT id, timestamp, capture_level,
                           natural_language_question, tool_called,
                           geography_referenced, indicators_returned,
                           sources_used, result_status, asker_sector,
                           marked_useful
                    FROM corpus.question_record
                    WHERE consent_version IS NOT NULL
                      AND capture_level IN ('full', 'minimal')
                      AND review_status = 'cleared'
                    ORDER BY timestamp DESC, id DESC
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            )
        ).all()

    return {
        "count": len(rows),
        "questions": [
            {
                "id": str(r.id),
                "timestamp": r.timestamp.isoformat() if r.timestamp else None,
                "capture_level": r.capture_level,
                "question": r.natural_language_question,
                "tool_called": r.tool_called,
                "geography": _geography_summary(r.geography_referenced),
                "indicators": list(r.indicators_returned or []),
                "sources": list(r.sources_used or []),
                "result_status": r.result_status,
                "asker_sector": r.asker_sector,
                "marked_useful": r.marked_useful,
            }
            for r in rows
        ],
    }


def _geography_summary(ref: object) -> list[dict[str, str]]:
    if isinstance(ref, list):
        return [
            {"type": str(item.get("type", "")), "name": str(item.get("name", ""))}
            for item in ref
            if isinstance(item, dict) and item.get("type")
        ]
    if isinstance(ref, dict) and ref.get("type"):
        return [{"type": str(ref.get("type", "")), "name": str(ref.get("name", ""))}]
    return []


@_published.get("/files/{filename}")
async def get_published_file(filename: str) -> FileResponse:
    """Serve a file listed in the current manifest."""
    manifest_path = _CORPUS_DIR / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(status_code=404, detail="manifest unavailable")

    try:
        manifest = json.loads(manifest_path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        raise HTTPException(status_code=404, detail="manifest unavailable") from exc

    allowed = {
        str(item.get("name"))
        for item in manifest.get("files", [])
        if isinstance(item, dict) and item.get("name")
    }
    if filename not in allowed:
        raise HTTPException(status_code=404, detail="file not published")

    path = _CORPUS_DIR / filename
    if not path.is_file() or path.parent != _CORPUS_DIR:
        raise HTTPException(status_code=404, detail="file unavailable")

    return FileResponse(
        path,
        media_type="application/gzip",
        filename=filename,
    )


@_published.get("/manifest")
async def get_manifest() -> dict[str, object]:
    manifest_path = _CORPUS_DIR / "manifest.json"
    if not manifest_path.exists():
        return {"available": False}
    try:
        data = json.loads(manifest_path.read_text())
        # Also list the actual files so the UI can link to them
        files = []
        for f in data.get("files", []):
            name = f.get("name", "")
            path = _CORPUS_DIR / name
            files.append(
                {
                    "name": name,
                    "sha256": f.get("sha256", ""),
                    "size_bytes": f.get("size_bytes", 0),
                    "exists": path.exists(),
                }
            )
        return {
            "available": True,
            "period": data.get("period"),
            "catalogue_version": data.get("catalogue_version"),
            "sanitisation_rules_version": data.get("sanitisation_rules_version"),
            "generator_git_sha": data.get("generator_git_sha"),
            "files": files,
        }
    except Exception:
        return {"available": False}


router.include_router(_published)
legacy_router = APIRouter(prefix="/v1/corpus", tags=["question bank"], include_in_schema=False)
legacy_router.include_router(_published)
