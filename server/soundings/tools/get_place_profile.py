"""get_place_profile tool — baseline summary of a place per spec §4.2.

Resolves `include` domains to indicator keys via catalogue prefix match,
then fans out via the orchestrator. Per-domain failures become caveats,
not errors.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.contracts.indicator_value import IndicatorValue
from soundings.contracts.observation import (
    ObservationSummary,
    ObservationSummaryItem,
)
from soundings.contracts.source_ref import SourceRef
from soundings.orchestration.errors import GeographyNotFoundError
from soundings.orchestration.orchestrator import IndicatorOrchestrator


class PlaceLink(BaseModel):
    id: str
    name: str


class PlaceHeader(BaseModel):
    id: str
    name: str
    type: str
    within: PlaceLink | None = None


class PeerComparison(BaseModel):
    """Where a value sits among other places of the same type, in the same period."""

    peers: int
    below: int
    above: int
    median: float


class ProfileIndicator(IndicatorValue):
    label: str
    description: str | None = None
    notes: list[str] = Field(default_factory=list)
    peer_comparison: PeerComparison | None = None


class IndicatorName(BaseModel):
    indicator: str
    label: str


class GetPlaceProfileInput(BaseModel):
    place_id: str
    include: list[str] = Field(default_factory=list)
    source_mode: Literal["all", "stored", "live"] = Field(
        default="all",
        description=(
            "'stored' returns only figures Soundings already holds, which is quick; 'live' only "
            "those fetched from their publisher on request. Leave as 'all' to answer a question."
        ),
    )


class GetPlaceProfileOutput(BaseModel):
    place: PlaceHeader
    indicators: list[ProfileIndicator] = Field(default_factory=list)
    # Published for this type of place, but not for this one.
    missing: list[IndicatorName] = Field(default_factory=list)
    # Not fetched this time: the source gave an error or took too long.
    failed: list[IndicatorName] = Field(default_factory=list)
    # Left out because of source_mode.
    not_requested: list[IndicatorName] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    partial: bool = False
    observations_summary: ObservationSummary | None = None


@dataclass(frozen=True)
class _CatalogueEntry:
    label: str
    description: str | None
    higher_is: Literal["better", "worse", "neutral"] | None
    caveats: list[str]
    available_at: list[str]
    source_id: str
    source_mode: str


async def get_place_profile(
    input: GetPlaceProfileInput,
    orchestrator: IndicatorOrchestrator,
    engine: AsyncEngine,
) -> GetPlaceProfileOutput:
    header = await _resolve_place_header(engine, input.place_id)
    matching = await _resolve_indicators(engine, input.include, header.type)
    wanted = {
        key: meta
        for key, meta in matching.items()
        if input.source_mode in ("all", meta.source_mode)
    }
    result = await orchestrator.fetch(
        indicator_keys=list(wanted),
        place_id=input.place_id,
        period=None,
    )
    enriched = await _enrich(engine, input.place_id, result.values, wanted)
    found = {ind.indicator for ind in enriched if ind.value is not None}
    observations_summary = await _observations_summary(engine, input.place_id)
    return GetPlaceProfileOutput(
        place=header,
        indicators=enriched,
        missing=[
            IndicatorName(indicator=key, label=meta.label)
            for key, meta in wanted.items()
            if key not in found
            and key not in result.failed
            and header.type in meta.available_at
            and _covers(meta.source_id, header.id)
        ],
        failed=[IndicatorName(indicator=key, label=wanted[key].label) for key in result.failed],
        not_requested=[
            IndicatorName(indicator=key, label=meta.label)
            for key, meta in matching.items()
            if key not in wanted
        ],
        sources=result.sources,
        caveats=result.caveats,
        partial=result.partial,
        observations_summary=observations_summary,
    )


async def _enrich(
    engine: AsyncEngine,
    place_id: str,
    indicators: list[IndicatorValue],
    catalogue: dict[str, _CatalogueEntry],
) -> list[ProfileIndicator]:
    """Attach what each figure means (from the catalogue) and how it compares
    with same-type peers, excluding self."""
    if not indicators:
        return []

    comparisons = await _compare_with_peers(engine, place_id, indicators)
    out: list[ProfileIndicator] = []
    for ind in indicators:
        meta = catalogue[ind.indicator]
        comparison = comparisons.get(ind.indicator)
        out.append(
            ProfileIndicator(
                **ind.model_dump(exclude={"higher_is", "benchmark_percentile"}),
                higher_is=meta.higher_is,
                benchmark_percentile=(
                    comparison.below / comparison.peers * 100 if comparison else None
                ),
                label=meta.label,
                description=meta.description,
                notes=[
                    note
                    for note in (c.removeprefix("series_break:").strip() for c in meta.caveats)
                    if note not in ind.caveats
                ],
                peer_comparison=comparison,
            )
        )
    return out


async def _compare_with_peers(
    engine: AsyncEngine,
    place_id: str,
    indicators: list[IndicatorValue],
) -> dict[str, PeerComparison]:
    """Single batched query: where every value sits among same-type peers,
    excluding the place itself.

    Peers count only in the same period, so a place is never ranked against
    another place's older figures.

    Indicators with zero peers in `data.indicator_value` (passthrough-only
    sources, or peer universes that haven't been loaded yet) are omitted
    from the result.
    """
    with_values = [(i.indicator, i.period, i.value) for i in indicators if i.value is not None]
    if not with_values:
        return {}

    keys, periods, values = (list(column) for column in zip(*with_values, strict=True))
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    WITH queried AS (
                        SELECT * FROM unnest(:keys ::text[], :periods ::text[], :vals ::float8[])
                            AS t(indicator_key, period, value)
                    ),
                    ptype AS (
                        SELECT type FROM geography.place WHERE id = :place_id
                    ),
                    peers AS (
                        SELECT iv.indicator_key, iv.period, iv.value
                        FROM data.indicator_value iv
                        JOIN geography.place p ON p.id = iv.place_id
                        WHERE iv.place_id <> :place_id
                          AND iv.indicator_key = ANY(:keys)
                          AND iv.value IS NOT NULL
                          AND p.type = (SELECT type FROM ptype)
                    )
                    SELECT
                        q.indicator_key,
                        COUNT(p.value) FILTER (WHERE p.value < q.value) AS below,
                        COUNT(p.value) FILTER (WHERE p.value > q.value) AS above,
                        percentile_cont(0.5) WITHIN GROUP (ORDER BY p.value) AS median,
                        COUNT(p.value) AS total
                    FROM queried q
                    LEFT JOIN peers p
                        ON p.indicator_key = q.indicator_key AND p.period = q.period
                    GROUP BY q.indicator_key
                    """
                ),
                {"keys": keys, "periods": periods, "vals": values, "place_id": place_id},
            )
        ).all()
    return {
        r.indicator_key: PeerComparison(
            peers=r.total, below=r.below, above=r.above, median=float(r.median)
        )
        for r in rows
        if r.total
    }


async def _resolve_place_header(engine: AsyncEngine, place_id: str) -> PlaceHeader:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    SELECT p.id, p.name, p.type, parent.id AS within_id, parent.name AS within_name
                    FROM geography.place p
                    LEFT JOIN LATERAL (
                        SELECT pp.id, pp.name FROM geography.current_place_hierarchy h
                        JOIN geography.place pp ON pp.id = h.parent_id
                        WHERE h.child_id = p.id AND pp.code <> p.code
                          AND pp.type IN ('ltla24', 'region', 'country')
                        ORDER BY array_position(
                            ARRAY['ltla24', 'region', 'country'], pp.type::text
                        ), pp.name
                        LIMIT 1
                    ) parent ON true
                    WHERE p.id = :id
                    """
                ),
                {"id": place_id},
            )
        ).first()
    if row is None:
        raise GeographyNotFoundError(place_id)
    within = PlaceLink(id=row.within_id, name=row.within_name) if row.within_id else None
    return PlaceHeader(id=row.id, name=row.name, type=row.type, within=within)


async def _observations_summary(engine: AsyncEngine, place_id: str) -> ObservationSummary | None:
    """Per-theme aggregate of observations submitted for ``place_id``.

    Groups ``data.observation`` by theme, joining ``data.organisation`` for
    org names. Returns ``None`` when the place has no observations, so a place
    page can show "no local observations yet" instead of an empty summary.
    """
    sql = text(
        """
        SELECT
            o.theme,
            count(*) AS count,
            max(o.submitted_at) AS latest,
            array_agg(DISTINCT org.name) AS org_names
        FROM data.observation o
        JOIN data.organisation org ON org.id = o.organisation_id
        WHERE o.place_id = :place_id
        GROUP BY o.theme
        ORDER BY latest DESC
        """
    )
    async with engine.connect() as conn:
        rows = (await conn.execute(sql, {"place_id": place_id})).all()

    if not rows:
        return None

    items = [
        ObservationSummaryItem(
            theme=r.theme,
            count=r.count,
            latest_submission=r.latest,
            organisation_names=list(r.org_names or []),
        )
        for r in rows
    ]
    return ObservationSummary(
        total_observations=sum(i.count for i in items),
        themes=items,
    )


# Where nations publish their own version of the same thing, the others' versions
# aren't "missing" there. Nations are the first letter of an ONS code.
_NATIONS_COVERED = {
    "mhclg.imd2025": "ESN",
    "gov_wales.wimd2025": "W",
    "oscr": "S",
    "charity_commission": "EWN",
}


def _covers(source_id: str, place_id: str) -> bool:
    nation = place_id.partition(":")[2][:1]
    return nation in _NATIONS_COVERED.get(source_id, nation)


async def _resolve_indicators(
    engine: AsyncEngine, include: list[str], place_type: str
) -> dict[str, _CatalogueEntry]:
    """Catalogue entries for `include`: domains, or exact indicator keys.

    A domain covers only what is published for this type of place. An indicator
    asked for by name is kept, so that the caller is told why there is no value.
    """
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT i.key, i.label, i.description, i.higher_is, i.caveats, i.available_at,
                           i.source_id,
                           CASE s.mode WHEN 'loader' THEN 'stored' ELSE 'live' END AS source_mode
                    FROM catalogue.indicator i
                    JOIN catalogue.source s ON s.id = i.source_id
                    WHERE i.key = ANY(:exact)
                       OR ((:everything OR i.key LIKE ANY(:patterns))
                           AND :place_type = ANY(i.available_at))
                    ORDER BY i.key
                    """
                ),
                {
                    "exact": include,
                    "everything": not include,
                    "patterns": [f"{domain}.%" for domain in include],
                    "place_type": place_type,
                },
            )
        ).all()
    return {
        r.key: _CatalogueEntry(
            label=r.label,
            description=r.description,
            higher_is=r.higher_is,
            caveats=[str(c) for c in r.caveats or []],
            available_at=list(r.available_at),
            source_id=r.source_id,
            source_mode=r.source_mode,
        )
        for r in rows
    }


TOOL_NAME = "get_place_profile"
TOOL_DESCRIPTION = (
    "Baseline summary of a place: returns the indicators in the requested "
    "domains, what each one means, how it compares with similar places, and "
    "provenance and caveats."
)


def tool_spec() -> dict[str, object]:
    return {
        "name": TOOL_NAME,
        "description": TOOL_DESCRIPTION,
        "input_schema": GetPlaceProfileInput.model_json_schema(),
        "output_schema": GetPlaceProfileOutput.model_json_schema(),
    }
