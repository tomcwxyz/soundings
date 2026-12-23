"""Sends contributor emails through Resend (see ADR 0006)."""

from typing import Protocol

import httpx

from soundings.alerts.resend import RESEND_ENDPOINT


class EmailSender(Protocol):
    async def send(self, to: str, subject: str, body: str) -> None: ...


class ResendEmailSender:
    def __init__(
        self, api_key: str, from_address: str, *, http_client: httpx.AsyncClient | None = None
    ) -> None:
        self._api_key = api_key
        self._from = from_address
        self._client = http_client

    async def send(self, to: str, subject: str, body: str) -> None:
        if self._client is None:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await self._post(client, to, subject, body)
        else:
            await self._post(self._client, to, subject, body)

    async def _post(self, client: httpx.AsyncClient, to: str, subject: str, body: str) -> None:
        response = await client.post(
            RESEND_ENDPOINT,
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={"from": self._from, "to": [to], "subject": subject, "text": body},
        )
        response.raise_for_status()


def build_email_sender(api_key: str, from_address: str) -> EmailSender | None:
    """None unless both are set, so sign-in says it is unavailable."""
    return ResendEmailSender(api_key, from_address) if api_key and from_address else None
