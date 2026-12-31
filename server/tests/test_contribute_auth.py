"""Who gets a sign-in link, and what the link does."""

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from soundings.app import app
from soundings.contribute import access as access_module
from soundings.contribute.contact import email_hash
from soundings.db.engine import get_engine
from tests.contributors import (
    PLACE_ID,
    Contributors,
    add_organisation,
    clear_contributors,
    contributor_app,
)

pytestmark = pytest.mark.integration

ORG_ID = "GB-CHC-4000000"
SIGNUP = {"name": "Acme Community Project", "email": "sam@acme.org", "primary_place_id": PLACE_ID}


@pytest_asyncio.fixture
async def site() -> AsyncIterator[Contributors]:
    await clear_contributors()
    async with contributor_app() as contributors:
        yield contributors
    await clear_contributors()


async def _ask(site: Contributors, email: str, org_id: str = ORG_ID) -> None:
    response = await site.client.post(
        "/v1/contribute/request-link", json={"organisation_id": org_id, "email": email}
    )
    assert response.status_code == 200, response.text
    # The same whatever was decided.
    assert response.json() == {"status": "received"}


async def _verify(site: Contributors, token: str) -> int:
    response = await site.client.post("/v1/contribute/verify-link", json={"token": token})
    return response.status_code


# -- Registered organisations ------------------------------------------------


async def test_registered_contact_address_gets_a_link(site: Contributors) -> None:
    await add_organisation(
        ORG_ID, "Test Org", contact_email_sha256=email_hash("sam@gmail.com") or ""
    )
    await _ask(site, "Sam@Gmail.com")
    assert [to for to, _ in site.emails.sent] == ["sam@gmail.com"]
    assert "Test Org" in site.emails.sent[0][1]
    assert site.alerts == []


async def test_address_at_registered_website_gets_a_link(site: Contributors) -> None:
    await add_organisation(ORG_ID, "Test Org", website_domain="testorg.org.uk")
    await _ask(site, "sam@testorg.org.uk")
    assert len(site.emails.sent) == 1


@pytest.mark.parametrize(
    "email", ["sam@elsewhere.org", "sam@eviltestorg.org.uk", "sam@testorg.org.uk.evil.com"]
)
async def test_other_addresses_wait_for_a_check(site: Contributors, email: str) -> None:
    await add_organisation(ORG_ID, "Test Org", website_domain="testorg.org.uk")
    await _ask(site, email)
    await _ask(site, email)
    assert site.emails.sent == []
    assert len(site.alerts) == 1  # asking twice doesn't tell the owner twice
    assert email in site.alerts[0]


async def test_a_website_shared_by_two_organisations_proves_nothing(site: Contributors) -> None:
    await add_organisation(ORG_ID, "Test Org", website_domain="shared.org.uk")
    await add_organisation("GB-CHC-4000001", "Other Org", website_domain="shared.org.uk")
    await _ask(site, "sam@shared.org.uk")
    assert site.emails.sent == []


async def test_organisation_without_contact_details_waits(site: Contributors) -> None:
    await add_organisation(ORG_ID, "Test Org")
    await _ask(site, "sam@testorg.org.uk")
    assert site.emails.sent == []
    assert len(site.alerts) == 1


async def test_unknown_organisation_is_not_revealed(site: Contributors) -> None:
    await _ask(site, "sam@testorg.org.uk", org_id="GB-CHC-9999999")
    assert site.emails.sent == []
    assert site.alerts == []


async def test_approval_sends_a_link_and_is_remembered(site: Contributors) -> None:
    await add_organisation(ORG_ID, "Test Org")
    await _ask(site, "sam@elsewhere.org")
    [request] = await site.access.pending()
    assert await site.access.approve(request["id"]) == ORG_ID
    assert await _verify(site, site.emails.last_token) == 200

    await _ask(site, "sam@elsewhere.org")
    assert len(site.emails.sent) == 2
    await _ask(site, "someone-else@elsewhere.org")
    assert len(site.emails.sent) == 2
    assert await site.access.approve(request["id"]) is None


# -- New organisations -------------------------------------------------------


async def test_new_organisation_is_only_created_once_approved(site: Contributors) -> None:
    response = await site.client.post("/v1/contribute/signup", json=SIGNUP)
    assert response.json() == {"status": "received"}
    count = text("SELECT count(*) FROM data.organisation WHERE source_id = 'ctx.manual_signup'")
    async with get_engine().connect() as conn:
        assert await conn.scalar(count) == 0
    assert site.emails.sent == []

    [request] = await site.access.pending()
    org_id = await site.access.approve(request["id"])
    assert org_id is not None
    async with get_engine().connect() as conn:
        place = await conn.scalar(
            text("SELECT place_id FROM data.organisation_operates_in WHERE organisation_id = :id"),
            {"id": org_id},
        )
    assert place == PLACE_ID
    assert await _verify(site, site.emails.last_token) == 200


async def test_taking_the_same_name_does_not_give_access(site: Contributors) -> None:
    ids = []
    for email in ("sam@acme.org", "imposter@evil.com"):
        await site.client.post("/v1/contribute/signup", json={**SIGNUP, "email": email})
        [request] = await site.access.pending()
        ids.append(await site.access.approve(request["id"]))
    assert ids[0] != ids[1]
    assert not await site.access.may_sign_in(ids[0] or "", "imposter@evil.com")


async def test_rejecting_removes_the_request(site: Contributors) -> None:
    await site.client.post("/v1/contribute/signup", json=SIGNUP)
    [request] = await site.access.pending()
    assert await site.access.reject(request["id"])
    assert await site.access.pending() == []
    assert not await site.access.reject(uuid4())


async def test_failed_email_leaves_the_request_waiting(site: Contributors) -> None:
    await site.client.post("/v1/contribute/signup", json=SIGNUP)
    [request] = await site.access.pending()
    site.emails.fail = True
    with pytest.raises(RuntimeError):
        await site.access.approve(request["id"])
    assert len(await site.access.pending()) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"email": "not-an-email"},
        {"email": "a@b.org\nBcc: x@y.org"},
        {"name": " "},
        {"name": "Acme\nHello"},
        {"primary_place_id": "ltla24:nowhere"},
    ],
)
async def test_signup_checks_its_input(site: Contributors, change: dict[str, str]) -> None:
    response = await site.client.post("/v1/contribute/signup", json={**SIGNUP, **change})
    assert response.status_code == 422
    assert await site.access.pending() == []


# -- Limits ------------------------------------------------------------------


async def test_one_address_is_sent_only_a_few_links_an_hour(site: Contributors) -> None:
    await add_organisation(ORG_ID, "Test Org", website_domain="testorg.org.uk")
    for _ in range(7):
        await _ask(site, "sam@testorg.org.uk")
    assert len(site.emails.sent) == 5


async def test_one_visitor_can_only_make_a_few_requests(site: Contributors) -> None:
    headers = {"X-Forwarded-For": "8.8.8.8"}
    codes = [
        (await site.client.post("/v1/contribute/signup", json=SIGNUP, headers=headers)).status_code
        for _ in range(6)
    ]
    assert codes == [200] * 5 + [429]


async def test_a_full_queue_does_not_block_people_we_can_confirm(
    site: Contributors, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(access_module, "MAX_PENDING_REQUESTS", 0)
    await add_organisation(ORG_ID, "Test Org", website_domain="testorg.org.uk")
    await _ask(site, "sam@testorg.org.uk")
    assert len(site.emails.sent) == 1
    unconfirmed = {"organisation_id": ORG_ID, "email": "sam@elsewhere.org"}
    assert (
        await site.client.post("/v1/contribute/request-link", json=unconfirmed)
    ).status_code == 503
    assert (await site.client.post("/v1/contribute/signup", json=SIGNUP)).status_code == 503


# -- Links and the session ---------------------------------------------------


async def test_link_signs_in_once(site: Contributors) -> None:
    await add_organisation(ORG_ID, "Test Org", website_domain="testorg.org.uk")
    assert (await site.client.get("/v1/contribute/session")).status_code == 401
    await _ask(site, "sam@testorg.org.uk")

    response = await site.client.post(
        "/v1/contribute/verify-link", json={"token": site.emails.last_token}
    )
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    for attribute in ("httponly", "samesite=strict", "max-age=86400", "secure"):
        assert attribute in cookie

    session = await site.client.get("/v1/contribute/session")
    assert session.json() == {"organisation_id": ORG_ID, "organisation_name": "Test Org"}
    assert await _verify(site, site.emails.last_token) == 401


async def test_expired_and_made_up_links_are_refused(site: Contributors) -> None:
    await add_organisation(ORG_ID, "Test Org", website_domain="testorg.org.uk")
    await _ask(site, "sam@testorg.org.uk")
    async with get_engine().begin() as conn:
        await conn.execute(
            text(
                "UPDATE contribution.contributor_session "
                "SET created_at = now() - interval '2 hours', "
                "    expires_at = now() - interval '1 hour'"
            )
        )
    assert await _verify(site, site.emails.last_token) == 401
    assert await _verify(site, "not-a-real-token") == 401


async def test_unavailable_until_email_is_set_up(site: Contributors) -> None:
    site.links._sender = None
    response = await site.client.post("/v1/contribute/signup", json=SIGNUP)
    assert response.status_code == 503
    app.state.magic_link_service = None
    assert await _verify(site, "anything") == 503


# -- Finding an organisation -------------------------------------------------


async def test_find_organisation_by_name(site: Contributors) -> None:
    await add_organisation("GB-CHC-4000001", "Friends of Zebra_Park")
    await add_organisation(ORG_ID, "Zebra_Park Trust")
    await add_organisation("GB-CHC-4000002", "ZebraXPark")
    response = await site.client.get("/v1/contribute/organisations", params={"q": "zebra_park"})
    assert [o["name"] for o in response.json()] == ["Zebra_Park Trust", "Friends of Zebra_Park"]
