"""GET /v1/place/{place_id}/geometry and GET /v1/place/{place_id}/peers/geometry.

Returns GeoJSON for a single place or its peers (same `type`, excluding
the place itself). Stored boundaries are already generalised for display;
never simplify again in angular degrees, which erases small urban areas.

Peer geometries optionally join `data.indicator_value` to attach the
indicator value and percentile for a given indicator/period.

GET /v1/place/{place_id}/amenities/geometry merges OSM amenity point
features across multiple infrastructure indicators into a single
FeatureCollection. Per-indicator failures degrade gracefully.
"""

import json

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from soundings.contracts.temporal import parse_period
from soundings.tools.get_sub_areas import resolve_sub_area_type

router = APIRouter(prefix="/v1")


@router.get("/place/{place_id}/geometry")
async def get_place_geometry(request: Request, place_id: str) -> dict[str, object]:
    engine = request.app.state.engine
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    SELECT
                        p.id,
                        p.name,
                        p.type,
                        ST_AsGeoJSON(p.geom, 5) AS geojson
                    FROM geography.place p
                    WHERE p.id = :place_id
                    """
                ),
                {"place_id": place_id},
            )
        ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="place not found")
    geometry = _parse_geojson(row.geojson)
    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "id": row.id,
            "name": row.name,
            "type": row.type,
        },
    }


# ST_AsGeoJSON is asked for 5 decimal places, about a metre: a third less to download.
def _parse_geojson(geojson_str: str | None) -> dict[str, object] | None:
    """ST_AsGeoJSON returns a text JSON string; parse it, or None if NULL."""
    if geojson_str is None:
        return None
    parsed: dict[str, object] = json.loads(geojson_str)
    return parsed


async def _map_period(conn: AsyncConnection, indicator: str | None, place_type: str) -> str | None:
    """One period for a whole map, so that places aren't coloured by figures from
    different times. It is the latest, unless that covers under half as many places
    as another: a period that is only partly published would leave most areas blank."""
    period: str | None = await conn.scalar(
        text(
            """
            WITH covered AS (
                SELECT v.period, count(*) AS places
                FROM geography.place p
                JOIN data.indicator_value v ON v.place_id = p.id
                WHERE p.type = :place_type
                  AND v.indicator_key = :indicator
                  AND v.value IS NOT NULL
                GROUP BY v.period
            )
            SELECT period FROM covered
            WHERE places * 2 >= (SELECT max(places) FROM covered)
            ORDER BY period DESC
            LIMIT 1
            """
        ),
        {"place_type": place_type, "indicator": indicator},
    )
    return period


async def _about_map(
    conn: AsyncConnection, indicator: str | None, period: str | None
) -> dict[str, object]:
    """What a legend needs, to say what the colours show."""
    entry = (
        await conn.execute(
            text("SELECT label, unit FROM catalogue.indicator WHERE key = :key"),
            {"key": indicator},
        )
    ).first()
    return {
        "label": entry.label if entry else None,
        "unit": entry.unit if entry else None,
        "period": period,
        "temporal": parse_period(period).model_dump(mode="json") if period else None,
    }


@router.get("/place/{place_id}/peers/geometry")
async def get_peer_geometry(
    request: Request,
    place_id: str,
    indicator: str | None = Query(default=None),
    period: str | None = Query(default=None),
) -> dict[str, object]:
    """GeoJSON FeatureCollection of peer places (same `type`, excluding
    the given place). Each feature's properties carry {id, name, value,
    percentile} where value/percentile come from a left join on
    `data.indicator_value` for the given indicator/period."""
    engine = request.app.state.engine
    async with engine.connect() as conn:
        place_row = (
            await conn.execute(
                text("SELECT type FROM geography.place WHERE id = :place_id"),
                {"place_id": place_id},
            )
        ).first()
        if place_row is None:
            raise HTTPException(status_code=404, detail="place not found")
        place_type = place_row.type
        period = period or await _map_period(conn, indicator, place_type)
        about = await _about_map(conn, indicator, period)

        rows = (
            await conn.execute(
                text(
                    """
                    WITH peer_values AS (
                        SELECT
                            p.id,
                            p.name,
                            iv.value
                        FROM geography.place p
                        LEFT JOIN data.indicator_value iv
                            ON iv.place_id = p.id
                            AND iv.indicator_key = :indicator
                            AND iv.period = :period
                        WHERE p.type = :place_type
                            AND p.id <> :place_id
                    ),
                    ranked AS (
                        SELECT
                            pv.*,
                            RANK() OVER (
                                ORDER BY pv.value DESC NULLS LAST
                            ) AS rank,
                            COUNT(pv.value) OVER () AS n_with_values
                        FROM peer_values pv
                    )
                    SELECT
                        r.id,
                        r.name,
                        r.value,
                        r.rank,
                        r.n_with_values,
                        ST_AsGeoJSON(p.geom, 5) AS geojson
                    FROM ranked r
                    JOIN geography.place p ON p.id = r.id
                    """
                ),
                {
                    "place_id": place_id,
                    "place_type": place_type,
                    "indicator": indicator,
                    "period": period,
                },
            )
        ).all()

    features: list[dict[str, object]] = []
    for r in rows:
        geometry = _parse_geojson(r.geojson)
        percentile = _percentile_from_rank(r.rank, r.n_with_values)
        features.append(
            {
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "id": r.id,
                    "name": r.name,
                    "value": float(r.value) if r.value is not None else None,
                    "percentile": percentile,
                },
            }
        )
    return {"type": "FeatureCollection", "features": features, **about}


def _percentile_from_rank(rank: int | None, n: int) -> float | None:
    """`(n - rank) / (n - 1) * 100`. Top = 100, bottom = 0.
    Undefined when n <= 1 or value is missing."""
    if rank is None or n is None or n <= 1 or rank > n:
        return None
    return (n - rank) / (n - 1) * 100.0


@router.get("/place/{place_id}/children/geometry")
async def get_children_geometry(
    request: Request,
    place_id: str,
    indicator: str = Query(...),
    period: str | None = Query(default=None),
    child_type: str = Query(default="auto"),
) -> dict[str, object]:
    """FeatureCollection of current sub-areas (LSOAs or Scottish Data Zones)
    coloured by an indicator, for one period: see `_map_period`. Children
    without a value are excluded so the caller can detect 'no sub-area data' and
    fall back to peer mode."""
    engine = request.app.state.engine
    async with engine.connect() as conn:
        available = await conn.execute(
            text("SELECT available_at FROM catalogue.indicator WHERE key = :key"),
            {"key": indicator},
        )
        indicator_row = available.first()
        geography_types = list(indicator_row.available_at) if indicator_row else []
        child_type = resolve_sub_area_type(place_id, child_type, geography_types)
        period = period or await _map_period(conn, indicator, child_type)
        about = await _about_map(conn, indicator, period)
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT c.id, c.name,
                           ST_AsGeoJSON(c.geom, 5) AS geojson,
                           iv.value
                    FROM geography.current_place_hierarchy h
                    JOIN geography.place c ON c.id = h.child_id
                    LEFT JOIN data.indicator_value iv
                        ON iv.place_id = c.id
                        AND iv.indicator_key = :indicator
                        AND iv.period = :period
                    WHERE h.parent_id = :place_id
                      AND c.type = :child_type
                      AND c.geom IS NOT NULL
                    """
                ),
                {
                    "place_id": place_id,
                    "indicator": indicator,
                    "period": period,
                    "child_type": child_type,
                },
            )
        ).all()

    features: list[dict[str, object]] = []
    for r in rows:
        if r.value is None:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": _parse_geojson(r.geojson),
                "properties": {"id": r.id, "name": r.name, "value": float(r.value)},
            }
        )
    return {"type": "FeatureCollection", "features": features, **about}


@router.get("/geographies/{place_type}/geometry")
async def get_geographies_geometry(
    request: Request,
    place_type: str,
    indicator: str = Query(...),
    period: str | None = Query(default=None),
    large: bool = Query(default=False),
) -> dict[str, object]:
    """GeoJSON FeatureCollection of ALL places of `place_type`, coloured by an
    indicator (value + percentile). The national counterpart to
    `peers/geometry` (which is relative to one place), for one period: see
    `_map_period`. Large layers (lsoa21) require `large=true`."""
    if place_type in {"lsoa21", "dz22", "dz11"} and not large:
        raise HTTPException(
            status_code=422,
            detail=f"{place_type} is a large layer; pass large=true to confirm",
        )
    engine = request.app.state.engine
    async with engine.connect() as conn:
        period = period or await _map_period(conn, indicator, place_type)
        about = await _about_map(conn, indicator, period)
        rows = (
            await conn.execute(
                text(
                    """
                    WITH area_values AS (
                        SELECT p.id, p.name, iv.value
                        FROM geography.place p
                        LEFT JOIN data.indicator_value iv
                            ON iv.place_id = p.id
                            AND iv.indicator_key = :indicator
                            AND iv.period = :period
                        WHERE p.type = :place_type
                    ),
                    ranked AS (
                        SELECT av.*,
                               RANK() OVER (ORDER BY av.value DESC NULLS LAST) AS rank,
                               COUNT(av.value) OVER () AS n_with_values
                        FROM area_values av
                    )
                    SELECT r.id, r.name, r.value, r.rank, r.n_with_values,
                           ST_AsGeoJSON(p.geom, 5) AS geojson
                    FROM ranked r
                    JOIN geography.place p ON p.id = r.id
                    """
                ),
                {"place_type": place_type, "indicator": indicator, "period": period},
            )
        ).all()

    features: list[dict[str, object]] = []
    for r in rows:
        features.append(
            {
                "type": "Feature",
                "geometry": _parse_geojson(r.geojson),
                "properties": {
                    "id": r.id,
                    "name": r.name,
                    "value": float(r.value) if r.value is not None else None,
                    "percentile": _percentile_from_rank(r.rank, r.n_with_values),
                },
            }
        )
    return {"type": "FeatureCollection", "features": features, **about}


@router.get("/place/{place_id}/amenities/geometry")
async def get_amenities_geometry(
    request: Request,
    place_id: str,
    indicators: str = Query(..., description="comma-separated indicator keys"),
) -> dict[str, object]:
    """Merged FeatureCollection of amenity point locations. Each indicator is
    routed to the adapter that owns it (per its catalogue source_id), so food
    banks come from Give Food while schools/GPs come from OSM. Per-indicator
    failures degrade to a partial collection rather than failing the request."""
    keys = [k.strip() for k in indicators.split(",") if k.strip()][:6]
    engine = request.app.state.engine
    registry = request.app.state.adapter_registry

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT key, source_id FROM catalogue.indicator WHERE key = ANY(:keys)"),
                {"keys": keys},
            )
        ).all()
    source_by_key = {r.key: r.source_id for r in rows}

    features: list[dict[str, object]] = []
    errors: list[str] = []
    warnings: list[str] = []
    provenance: dict[str, dict[str, object]] = {}
    for key in keys:
        source_id = source_by_key.get(key)
        if source_id is None:
            errors.append(f"{key}: unknown indicator")
            continue
        try:
            adapter = registry.adapter_for_source(source_id)
            fc = await adapter.amenity_locations(key, place_id)
        except Exception as exc:
            errors.append(f"{key}: {exc.__class__.__name__}")
            continue
        if fc:
            features.extend(fc.get("features", []))
            if isinstance(fc.get("warnings"), list):
                warnings.extend(w for w in fc["warnings"] if isinstance(w, str))
            if isinstance(fc.get("data_as_of"), str):
                provenance[key] = {
                    "data_as_of": fc["data_as_of"],
                    "cache_status": fc.get("cache_status", "cached"),
                }

    result: dict[str, object] = {"type": "FeatureCollection", "features": features}
    if errors:
        result["errors"] = errors
    if warnings:
        result["warnings"] = list(dict.fromkeys(warnings))
    if provenance:
        result["sources"] = provenance
    return result


@router.get("/place/{place_id}/organisations/geometry")
async def get_organisations_geometry(
    request: Request,
    place_id: str,
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, object]:
    """GeoJSON FeatureCollection of charity registered-address locations
    within a place. Each feature is a Point with properties: id, name,
    income, cause, register_url.

    Only charities with a postcode that resolves to a lat/lon are included.
    Charities that operate here but are registered elsewhere are NOT
    included (no coordinates for them).
    """
    engine = request.app.state.engine
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT o.id, o.name,
                           (o.raw->>'latest_income')::numeric AS income,
                           o.raw->>'postcode' AS postcode,
                           o.classification,
                           p.latitude, p.longitude
                    FROM data.organisation o
                    JOIN geography.postcode p
                        ON p.postcode = REPLACE(o.raw->>'postcode', ' ', '')
                    WHERE o.registered_address_place_id = :pid
                      AND p.latitude IS NOT NULL
                      AND p.longitude IS NOT NULL
                    ORDER BY (o.raw->>'latest_income')::numeric DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                {"pid": place_id, "limit": limit},
            )
        ).all()

    features: list[dict[str, object]] = []
    for r in rows:
        reg_no = r.id.split(":", 1)[1] if ":" in r.id else None
        register_url: str | None = None
        if reg_no:
            register_url = (
                "https://register-of-charities.charitycommission.gov.uk/"
                f"charity-search-/charity-details/{reg_no}"
            )
        classification = list(r.classification or [])
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [float(r.longitude), float(r.latitude)],
                },
                "properties": {
                    "id": r.id,
                    "name": r.name,
                    "income": float(r.income) if r.income is not None else None,
                    "cause": classification[0] if classification else None,
                    "register_url": register_url,
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}
