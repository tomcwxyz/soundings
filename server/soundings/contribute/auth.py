"""Magic-link sign-in for observation contributors.

We email a link holding a random token and store only the token's SHA-256 hash.
``POST /v1/contribute/verify-link`` exchanges the token for a signed cookie
(``soundings_contrib_session``) carrying the ``organisation_id``. Deciding who
may have a link is ``contribute.access``'s job.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from soundings.contribute.email import EmailSender, build_email_sender
from soundings.core.config import Settings

log = logging.getLogger(__name__)

# The contributor cookie lasts a day. The expiry is part of the signed payload,
# so the server enforces it rather than trusting the browser's Max-Age.
COOKIE_TTL_SECONDS = 86400

MIN_COOKIE_SECRET_CHARS = 32
# Published in this repository's history, so it must never be accepted.
_PUBLIC_COOKIE_SECRETS = frozenset({"soundings-dev-cookie-secret-change-me"})


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _resolve_cookie_secret(configured: str | None) -> str:
    """Use the configured secret, or a random one that lasts for this process.

    There is deliberately no built-in default: this repository is public, so a
    default would let anyone sign in as any organisation. The cost of leaving it
    unset is that contributors must sign in again after a restart.
    """
    if not configured:
        log.warning(
            "SOUNDINGS_CONTRIBUTOR_COOKIE_SECRET is not set; using a temporary secret. "
            "Contributor sign-ins will not survive a restart."
        )
        return secrets.token_urlsafe(48)
    if configured in _PUBLIC_COOKIE_SECRETS or len(configured) < MIN_COOKIE_SECRET_CHARS:
        raise ValueError(
            "SOUNDINGS_CONTRIBUTOR_COOKIE_SECRET must be a private random value of at least "
            f"{MIN_COOKIE_SECRET_CHARS} characters"
        )
    return configured


# Token lifetime: a magic link is only valid for 15 minutes after issue.
TOKEN_TTL_MINUTES = 15
MAX_LINKS_PER_HOUR = 5


def _hash_token(token: str) -> str:
    """SHA-256 hex digest of the raw token.  We store only the hash so a DB
    leak doesn't expose valid tokens."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class MagicLinkService:
    """Creates, emails and verifies sign-in links, and signs the session cookie."""

    def __init__(
        self,
        engine: AsyncEngine,
        email_sender: EmailSender | None,
        *,
        cookie_secret: str | None = None,
        site_url: str = "",
    ) -> None:
        self._engine = engine
        self._sender = email_sender
        self._site_url = site_url.rstrip("/")
        self._cookie_secret = _resolve_cookie_secret(cookie_secret)

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #

    @property
    def can_send(self) -> bool:
        return self._sender is not None

    async def send_link(self, organisation_id: str, organisation_name: str, email: str) -> None:
        """Email a sign-in link, unless this address has had several already."""
        async with self._engine.begin() as conn:
            recent = await conn.scalar(
                text(
                    "SELECT count(*) FROM contribution.contributor_session "
                    "WHERE email = :email AND created_at > :since"
                ),
                {"email": email, "since": _now() - timedelta(hours=1)},
            )
            if (recent or 0) >= MAX_LINKS_PER_HOUR:
                log.warning("Contributor sign-in link not sent: hourly limit reached")
                return
            token = await self.create_token(conn, organisation_id, email)
        await self.email_link(organisation_name, email, token)

    async def create_token(
        self,
        conn: AsyncConnection,
        organisation_id: str,
        email: str,
        *,
        minutes: int = TOKEN_TTL_MINUTES,
    ) -> str:
        """Store a new token's hash and return the token itself."""
        token = secrets.token_urlsafe(32)
        now = _now()
        await conn.execute(
            text("DELETE FROM contribution.contributor_session WHERE expires_at < :old"),
            {"old": now - timedelta(days=30)},
        )
        await conn.execute(
            text(
                "INSERT INTO contribution.contributor_session "
                "(organisation_id, email, token_hash, created_at, expires_at) "
                "VALUES (:oid, :email, :th, :now, :exp)"
            ),
            {
                "oid": organisation_id,
                "email": email,
                "th": _hash_token(token),
                "now": now,
                "exp": now + timedelta(minutes=minutes),
            },
        )
        return token

    async def email_link(
        self, organisation_name: str, email: str, token: str, *, minutes: int = TOKEN_TTL_MINUTES
    ) -> None:
        if self._sender is None:
            raise RuntimeError("contributor email is not configured")
        lasts = f"{minutes // 60} hours" if minutes >= 120 else f"{minutes} minutes"
        # After "#", so the token never reaches server logs or other sites.
        link = f"{self._site_url}/contribute#token={token}"
        await self._sender.send(
            email,
            "Sign in to Soundings",
            f"Use this link to share observations for {organisation_name}:\n\n{link}\n\n"
            f"It works once and lasts {lasts}. What you share is published under the "
            "organisation's name.\n\nIf you didn't ask for this, you can ignore it.\n",
        )

    async def verify_token(self, token: str) -> str | None:
        """Use up a token. Returns its ``organisation_id``, or ``None`` if it is
        unknown, already used, or expired."""
        async with self._engine.begin() as conn:
            organisation_id = await conn.scalar(
                text(
                    "UPDATE contribution.contributor_session SET used_at = :now "
                    "WHERE token_hash = :th AND used_at IS NULL AND expires_at > :now "
                    "RETURNING organisation_id"
                ),
                {"th": _hash_token(token), "now": _now()},
            )
        return cast(str | None, organisation_id)

    # ------------------------------------------------------------------ #
    # cookie signing / verification
    # ------------------------------------------------------------------ #

    def _signature(self, payload: str) -> str:
        return hmac.new(
            self._cookie_secret.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def sign_cookie_value(self, organisation_id: str) -> str:
        """Produce a signed cookie payload ``<org_id>.<expiry>.<hmac>``."""
        expires_at = int(_now().timestamp()) + COOKIE_TTL_SECONDS
        payload = f"{organisation_id}.{expires_at}"
        return f"{payload}.{self._signature(payload)}"

    def verify_cookie_value(self, value: str) -> str | None:
        """Verify a signed cookie payload and return the organisation_id, or
        ``None`` if it is malformed, tampered with, or expired."""
        payload, separator, sig = value.rpartition(".")
        # Compare as bytes: compare_digest raises on non-ASCII strings.
        if not separator or not hmac.compare_digest(
            sig.encode("utf-8"), self._signature(payload).encode("utf-8")
        ):
            return None
        organisation_id, separator, expires_at = payload.rpartition(".")
        if not separator or int(expires_at) <= _now().timestamp():
            return None
        return organisation_id

    # Expose the hasher for tests that need to compute a hash directly.
    _hash = staticmethod(_hash_token)


def build_magic_links(engine: AsyncEngine, settings: Settings) -> MagicLinkService:
    return MagicLinkService(
        engine,
        build_email_sender(os.environ.get("RESEND_API_KEY", ""), settings.email_from),
        cookie_secret=settings.contributor_cookie_secret,
        site_url=settings.public_site_url or settings.ui_origin,
    )
