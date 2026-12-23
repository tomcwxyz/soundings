"""build_default_pipeline — assemble the full six-rule sanitisation pipeline.

Loads:
- LSOA/MSOA names from `geography.place` for StripFineGeographyInFreeText
- Small-org names from `data.organisation`
- Loads spaCy `en_core_web_sm` via StripPersonalNamesViaNER constructor

Lives in `app.py`'s lifespan so the production server gets the full
rule set; tests can call it directly.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.capture.sanitisation.config import SanitisationConfig
from soundings.capture.sanitisation.direct_identifiers import StripDirectIdentifiers
from soundings.capture.sanitisation.fine_geography import StripFineGeographyInFreeText
from soundings.capture.sanitisation.normalise import (
    NormaliseAskerPurpose,
    ValidateConsentLevel,
)
from soundings.capture.sanitisation.personal_names import StripPersonalNamesViaNER
from soundings.capture.sanitisation.pipeline import SanitisationPipeline
from soundings.capture.sanitisation.small_orgs import StripSmallOrgNames


async def _load_fine_place_names(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT name FROM geography.place "
                    "WHERE type IN ('lsoa21', 'msoa21') AND name IS NOT NULL"
                )
            )
        ).all()
    return [row.name for row in rows]


async def _load_small_org_names(engine: AsyncEngine, threshold_gbp: int) -> list[str]:
    """Names of organisations whose income is under the threshold or unknown.

    Unknown counts as small: over-redacting costs little and exposing a tiny
    organisation costs more. Names shared with a council, region or country are
    left out, or an organisation registered as "Leeds" would hide the city.
    """
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT DISTINCT o.name FROM data.organisation o "
                    "WHERE COALESCE((o.raw->>'latest_income')::numeric, 0) < :threshold "
                    "AND NOT EXISTS ("
                    "  SELECT 1 FROM geography.place p "
                    "  WHERE lower(p.name) = lower(o.name) "
                    "  AND p.type NOT IN ('lsoa21', 'msoa21'))"
                ),
                {"threshold": threshold_gbp},
            )
        ).all()
    return [row.name for row in rows]


async def build_default_pipeline(
    engine: AsyncEngine, config: SanitisationConfig
) -> SanitisationPipeline:
    fine_place_names = await _load_fine_place_names(engine)
    small_org_names = await _load_small_org_names(engine, config.small_org.income_threshold_gbp)
    return SanitisationPipeline(
        rules=[
            StripDirectIdentifiers(),
            StripFineGeographyInFreeText(fine_place_names=fine_place_names),
            StripPersonalNamesViaNER(),
            StripSmallOrgNames(small_org_names=small_org_names),
            NormaliseAskerPurpose(),
            ValidateConsentLevel(),
        ]
    )
