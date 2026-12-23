"""Decides who may sign in for an organisation.

Someone gets a link straight away if their email address is
- the contact address the organisation gave the public register,
- at the website domain it gave the register, if no other organisation there
  lists that domain, or
- already approved by us for this organisation.

Everyone else, including organisations on no register, waits for the site owner
to check them with `python -m soundings.contribute.admin`.
"""

import asyncio
import re
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from soundings.contribute.auth import MagicLinkService
from soundings.contribute.contact import email_hash

# Both stop the forms being used to fill the owner's inbox, or other people's.
MAX_PENDING_REQUESTS = 50
MAX_REQUESTS_PER_VISITOR_PER_HOUR = 5
APPROVED_LINK_MINUTES = 24 * 60
MANUAL_SOURCE_ID = "ctx.manual_signup"


class AccessService:
    def __init__(
        self,
        engine: AsyncEngine,
        links: MagicLinkService,
        *,
        alert: Callable[..., None] | None = None,
    ) -> None:
        self._engine = engine
        self._links = links
        self._alert = alert
        # In memory only, like Ask's limits, so visitor addresses are never stored.
        self._requests: defaultdict[str, list[datetime]] = defaultdict(list)

    def admit(self, visitor: str | None) -> bool:
        """Count a request from this visitor. False if they've made too many."""
        cutoff = datetime.now(tz=UTC) - timedelta(hours=1)
        for address, times in list(self._requests.items()):
            self._requests[address] = [t for t in times if t > cutoff]
            if not self._requests[address]:
                del self._requests[address]
        if visitor is None:
            return True
        if len(self._requests[visitor]) >= MAX_REQUESTS_PER_VISITOR_PER_HOUR:
            return False
        self._requests[visitor].append(datetime.now(tz=UTC))
        return True

    async def has_room_to_check(self) -> bool:
        async with self._engine.connect() as conn:
            pending = await conn.scalar(
                text("SELECT count(*) FROM contribution.access_request WHERE approved_at IS NULL")
            )
        return (pending or 0) < MAX_PENDING_REQUESTS

    async def request_link(self, organisation_id: str, email: str) -> None:
        """Send a sign-in link, or ask the owner to check the person first."""
        async with self._engine.connect() as conn:
            name = await conn.scalar(
                text("SELECT name FROM data.organisation WHERE id = :id"), {"id": organisation_id}
            )
        if name is None:
            return
        if await self.may_sign_in(organisation_id, email):
            await self._links.send_link(organisation_id, name, email)
        else:
            await self._add_request(name, email, organisation_id=organisation_id)

    async def request_new_organisation(self, name: str, email: str, place_id: str) -> None:
        await self._add_request(name, email, place_id=place_id)

    async def may_sign_in(self, organisation_id: str, email: str) -> bool:
        async with self._engine.connect() as conn:
            allowed = await conn.scalar(
                text(
                    """
                    SELECT o.raw->>'contact_email_sha256' = :email_hash
                        OR (
                            o.raw->>'website_domain' = :domain
                            AND NOT EXISTS (
                                SELECT 1 FROM data.organisation other
                                WHERE other.raw->>'website_domain' = :domain
                                  AND other.source_id = o.source_id
                                  AND other.id <> o.id
                            )
                        )
                        OR EXISTS (
                            SELECT 1 FROM contribution.access_request r
                            WHERE r.organisation_id = o.id
                              AND r.email = :email
                              AND r.approved_at IS NOT NULL
                        )
                    FROM data.organisation o WHERE o.id = :id
                    """
                ),
                {
                    "id": organisation_id,
                    "email": email,
                    "email_hash": email_hash(email),
                    "domain": email.rpartition("@")[2],
                },
            )
        return bool(allowed)

    async def _add_request(
        self,
        name: str,
        email: str,
        *,
        organisation_id: str | None = None,
        place_id: str | None = None,
    ) -> None:
        async with self._engine.begin() as conn:
            request_id = await conn.scalar(
                text(
                    "INSERT INTO contribution.access_request "
                    "(organisation_id, organisation_name, place_id, email) "
                    "VALUES (:oid, :name, :place, :email) "
                    "ON CONFLICT DO NOTHING RETURNING id"
                ),
                {"oid": organisation_id, "name": name, "place": place_id, "email": email},
            )
        if request_id is None or self._alert is None:
            return  # already waiting
        kind = organisation_id or "new organisation, not on a register"
        await asyncio.to_thread(
            self._alert,
            "Someone wants to contribute observations",
            f"{email} asked to contribute for {name} ({kind}).\n\n"
            "The email address doesn't match a public register, so please check they "
            "belong to the organisation. Then run one of:\n\n"
            f"  python -m soundings.contribute.admin approve {request_id}\n"
            f"  python -m soundings.contribute.admin reject {request_id}\n",
            source="contribute",
        )

    # -- For the site owner --------------------------------------------------

    async def pending(self) -> list[dict[str, Any]]:
        async with self._engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT id, organisation_id, organisation_name, place_id, email, created_at "
                    "FROM contribution.access_request WHERE approved_at IS NULL "
                    "ORDER BY created_at"
                )
            )
            return [dict(r._mapping) for r in rows]

    async def approve(self, request_id: UUID) -> str | None:
        """Approve and email a link. Returns the organisation id, or None if not found."""
        async with self._engine.begin() as conn:
            request = (
                await conn.execute(
                    text(
                        "UPDATE contribution.access_request SET approved_at = now() "
                        "WHERE id = :id AND approved_at IS NULL "
                        "RETURNING organisation_id, organisation_name, place_id, email"
                    ),
                    {"id": request_id},
                )
            ).first()
            if request is None:
                return None
            organisation_id: str = request.organisation_id or _new_id(request.organisation_name)
            if request.organisation_id is None:
                await conn.execute(
                    text(
                        "INSERT INTO data.organisation "
                        "(id, name, classification, source_id, retrieved_at, raw) VALUES "
                        "(:id, :name, ARRAY[]::varchar[], :source, now(), '{}'::jsonb)"
                    ),
                    {
                        "id": organisation_id,
                        "name": request.organisation_name,
                        "source": MANUAL_SOURCE_ID,
                    },
                )
                await conn.execute(
                    text(
                        "INSERT INTO data.organisation_operates_in (organisation_id, place_id) "
                        "VALUES (:oid, :pid)"
                    ),
                    {"oid": organisation_id, "pid": request.place_id},
                )
                await conn.execute(
                    text(
                        "UPDATE contribution.access_request SET organisation_id = :oid "
                        "WHERE id = :id"
                    ),
                    {"oid": organisation_id, "id": request_id},
                )
            # Inside the transaction: if the email fails, the request stays waiting.
            token = await self._links.create_token(
                conn, organisation_id, request.email, minutes=APPROVED_LINK_MINUTES
            )
            await self._links.email_link(
                request.organisation_name, request.email, token, minutes=APPROVED_LINK_MINUTES
            )
        return organisation_id

    async def reject(self, request_id: UUID) -> bool:
        async with self._engine.begin() as conn:
            result = await conn.execute(
                text(
                    "DELETE FROM contribution.access_request WHERE id = :id AND approved_at IS NULL"
                ),
                {"id": request_id},
            )
        return result.rowcount == 1


def _new_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40]
    # Two organisations can share a name.
    return f"ctx.{slug}_{uuid.uuid4().hex[:8]}"
