"""End-to-end integration test for the observation contribution flow.

Exercises the full path:
  1. POST /v1/contribute/signup        — ask to join as a new organisation
  2. Approval, then POST /v1/contribute/verify-link with the emailed token
  3. POST /v1/observations             — submit an observation (authenticated)
  4. POST /v1/tools/get_observations   — query the observation back
  5. POST /v1/tools/get_place_profile — verify the observation appears in
     the place profile's observations_summary

Marked ``@pytest.mark.integration`` because it requires a running Postgres
test database (``soundings_test`` on port 5433) with migrations applied.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text

from soundings.db.engine import get_engine
from tests.contributors import clear_contributors, contributor_app

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

THEME_KEY = "food_insecurity"
PLACE_ID = "ltla24:E06000004"
ORG_NAME = "Teesside Mutual Aid E2E"


async def _ensure_seed_data() -> None:
    """Insert the place, and clear the themes as start-up should restore them."""
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM data.observation"))
        await conn.execute(text("DELETE FROM catalogue.theme"))
        await conn.execute(
            text(
                "INSERT INTO geography.place (id, type, code, name) VALUES "
                "(:pid, 'ltla24', 'E06000004', 'Middlesbrough') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"pid": PLACE_ID},
        )


@pytest_asyncio.fixture(autouse=True)
async def _cleanup() -> AsyncIterator[None]:
    """Remove rows created by this test so each run starts clean."""
    yield
    await clear_contributors()


async def test_full_observation_flow() -> None:
    """signup -> authenticate -> submit -> query -> profile."""
    await _ensure_seed_data()

    async with contributor_app() as site:
        ac = site.client
        # ---------------------------------------------------------- #
        # 1-2. Ask to join, be approved, and follow the emailed link.
        # ---------------------------------------------------------- #
        signup_resp = await ac.post(
            "/v1/contribute/signup",
            json={
                "name": ORG_NAME,
                "email": "contact@teesside-mutual-e2e.org",
                "primary_place_id": PLACE_ID,
            },
        )
        assert signup_resp.status_code == 200, signup_resp.text
        [request] = await site.access.pending()
        await site.access.approve(request["id"])
        verify_resp = await ac.post(
            "/v1/contribute/verify-link", json={"token": site.emails.last_token}
        )
        org_id = verify_resp.json()["organisation_id"]

        # ---------------------------------------------------------- #
        # 3. Submit an observation.
        # ---------------------------------------------------------- #
        submit_resp = await ac.post(
            "/v1/observations",
            json={
                "organisation_id": org_id,
                "place_id": PLACE_ID,
                "period_start": "2026-08-01",
                "theme": THEME_KEY,
                "statement": (
                    "We distributed 340 food parcels in August 2026, up from 210 in August 2025."
                ),
                "value": 340,
                "unit": "food parcels",
                "evidence_type": "quantitative",
                "methodology_note": "Monthly food bank distribution records.",
                "confidence": "high",
            },
        )
        assert submit_resp.status_code == 201, submit_resp.text
        assert submit_resp.json()["status"] == "accepted"
        assert "observation_id" in submit_resp.json()

        # ---------------------------------------------------------- #
        # 4. Query via get_observations tool.
        # ---------------------------------------------------------- #
        obs_resp = await ac.post(
            "/v1/tools/get_observations",
            json={"place_id": PLACE_ID, "theme": THEME_KEY},
        )
        assert obs_resp.status_code == 200, obs_resp.text
        obs_data = obs_resp.json()
        assert obs_data["total"] >= 1
        observation = obs_data["observations"][0]
        assert observation["organisation_name"] == ORG_NAME
        assert observation["theme"] == THEME_KEY
        assert observation["value"] == 340
        assert observation["place_name"] == "Middlesbrough"

        # ---------------------------------------------------------- #
        # 5. Verify it appears in the place profile summary.
        # ---------------------------------------------------------- #
        profile_resp = await ac.post(
            "/v1/tools/get_place_profile",
            json={"place_id": PLACE_ID},
        )
        assert profile_resp.status_code == 200, profile_resp.text
        profile = profile_resp.json()
        assert profile["observations_summary"] is not None
        assert profile["observations_summary"]["total_observations"] >= 1
        theme_item = next(
            t for t in profile["observations_summary"]["themes"] if t["theme"] == THEME_KEY
        )
        assert theme_item["count"] >= 1
        assert ORG_NAME in theme_item["organisation_names"]
