"""Shared set-up for the contributor sign-in tests."""

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from soundings.app import app
from soundings.contribute.access import AccessService
from soundings.contribute.auth import MagicLinkService
from soundings.db.engine import get_engine

PLACE_ID = "ltla24:E06000005"
SOURCE_ID = "contribute-test"


class FakeEmails:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail = False

    async def send(self, to: str, subject: str, body: str) -> None:
        if self.fail:
            raise RuntimeError("email service is down")
        self.sent.append((to, body))

    @property
    def last_token(self) -> str:
        match = re.search(r"https://soundings\.example/contribute#token=(\S+)", self.sent[-1][1])
        assert match is not None
        return match[1]


@dataclass
class Contributors:
    client: AsyncClient
    emails: FakeEmails
    access: AccessService
    links: MagicLinkService
    alerts: list[str] = field(default_factory=list)


async def add_organisation(org_id: str, name: str, **raw: str) -> None:
    async with get_engine().begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO catalogue.source "
                "(id, label, publisher, licence, mode, rate_limit) VALUES "
                "(:sid, 'Test', 'Test', 'OGL-3.0', 'loader', '{}'::jsonb) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"sid": SOURCE_ID},
        )
        await conn.execute(
            text(
                "INSERT INTO data.organisation "
                "(id, name, classification, source_id, retrieved_at, raw) VALUES "
                "(:id, :name, ARRAY[]::varchar[], :sid, now(), "
                " jsonb_strip_nulls(jsonb_build_object("
                "   'contact_email_sha256', CAST(:hash AS text), "
                "   'website_domain', CAST(:domain AS text))))"
            ),
            {
                "id": org_id,
                "name": name,
                "sid": SOURCE_ID,
                "hash": raw.get("contact_email_sha256"),
                "domain": raw.get("website_domain"),
            },
        )


async def clear_contributors() -> None:
    async with get_engine().begin() as conn:
        for table in (
            "data.observation",
            "contribution.contributor_session",
            "contribution.access_request",
        ):
            await conn.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        await conn.execute(
            text(
                "DELETE FROM data.organisation_operates_in USING data.organisation o "
                "WHERE organisation_id = o.id AND o.source_id = 'ctx.manual_signup'"
            )
        )
        await conn.execute(
            text("DELETE FROM data.organisation WHERE source_id IN (:sid, 'ctx.manual_signup')"),
            {"sid": SOURCE_ID},
        )
        await conn.execute(text("DELETE FROM catalogue.source WHERE id = :sid"), {"sid": SOURCE_ID})


@asynccontextmanager
async def contributor_app() -> AsyncIterator[Contributors]:
    """The app, with emails and alerts captured rather than sent."""
    async with get_engine().begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO geography.place (id, type, code, name) VALUES "
                "(:pid, 'ltla24', 'E06000005', 'Darlington') ON CONFLICT (id) DO NOTHING"
            ),
            {"pid": PLACE_ID},
        )
    async with app.router.lifespan_context(app):
        emails = FakeEmails()
        alerts: list[str] = []
        links = MagicLinkService(get_engine(), emails, site_url="https://soundings.example/")
        access = AccessService(
            get_engine(), links, alert=lambda subject, body, source: alerts.append(body)
        )
        app.state.magic_link_service = links
        app.state.contributor_access = access
        # https, as the sign-in cookie is only sent over a secure connection.
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            yield Contributors(client, emails, access, links, alerts)
