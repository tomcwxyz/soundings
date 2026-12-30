"""Finds and downloads the quarterly homelessness tables for councils in England.

GOV.UK lists every edition on one page and replaces files when they are revised,
so new and corrected editions need no code change. Open Government Licence v3.0.
"""

import calendar
import re
from typing import Any

import httpx
from pydantic import BaseModel

LIVE_TABLES_URL = (
    "https://www.gov.uk/api/content/government/statistical-data-sets/live-tables-on-homelessness"
)
_TITLE = re.compile(
    r"Detailed local authority level tables: (\w+) to (\w+) (\d{4})\b(.*)", re.IGNORECASE
)
_QUARTERS = {
    ("january", "march"): 1,
    ("april", "june"): 2,
    ("july", "september"): 3,
    ("october", "december"): 4,
}


class Quarter(BaseModel):
    year: int
    number: int
    url: str

    @property
    def period(self) -> str:
        return f"{self.year}-Q{self.number}"

    @property
    def end_date(self) -> str:
        month = self.number * 3
        return f"{self.year}-{month:02d}-{calendar.monthrange(self.year, month)[1]}"

    @property
    def name(self) -> str:
        """As the tables' own titles put it, e.g. "april to june 2026"."""
        first, last = next(months for months, n in _QUARTERS.items() if n == self.number)
        return f"{first} to {last} {self.year}"


def quarters(attachments: list[dict[str, Any]]) -> list[Quarter]:
    """The calendar quarters listed, newest first."""
    found: dict[str, Quarter] = {}
    for attachment in attachments:
        match = _TITLE.match(attachment.get("title", ""))
        number = _QUARTERS.get((match[1].lower(), match[2].lower())) if match else None
        # The "Accessible" copy of one edition rounds the number of households.
        if match is None or number is None or "accessible" in match[4].lower():
            continue
        quarter = Quarter(year=int(match[3]), number=number, url=attachment["url"])
        found.setdefault(quarter.period, quarter)
    return sorted(found.values(), key=lambda q: q.period, reverse=True)


class HomelessnessClient:
    def __init__(self, http_client: httpx.AsyncClient | None = None) -> None:
        self._client = http_client

    async def list_quarters(self) -> list[Quarter]:
        page = (await self._get(LIVE_TABLES_URL)).json()
        return quarters(page["details"]["attachments"])

    async def download(self, quarter: Quarter) -> bytes:
        return (await self._get(quarter.url)).content

    async def _get(self, url: str) -> httpx.Response:
        if self._client is not None:
            response = await self._client.get(url)
        else:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                response = await client.get(url)
        response.raise_for_status()
        return response
