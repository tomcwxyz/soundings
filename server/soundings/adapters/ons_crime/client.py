"""Finds and downloads ONS's quarterly "Police Force Area data tables".

Each edition covers the 12 months to the end of a quarter. The dataset page
lists every edition, newest first, so a new release needs no code change.
Open Government Licence v3.0.
"""

import calendar
import re

import httpx
from pydantic import BaseModel

ONS_HOST = "https://www.ons.gov.uk"
DATASET_PATH = "/peoplepopulationandcommunity/crimeandjustice/datasets/policeforceareadatatables"
_EDITION = re.compile(r"^year\s+ending\s+([a-z]+)\s+(\d{4})$", re.IGNORECASE)
_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}


class CrimeEdition(BaseModel):
    period: str
    file_uri: str


def period_label(edition: str) -> str:
    """ "year ending June 2026" -> "2025-07 to 2026-06", which sorts by date."""
    match = _EDITION.fullmatch(edition.strip())
    month = _MONTHS.get(match[1].lower()) if match else None
    if match is None or month is None:
        raise ValueError(f"unrecognised crime edition: {edition!r}")
    year = int(match[2])
    start = f"{year}-01" if month == 12 else f"{year - 1}-{month + 1:02d}"
    return f"{start} to {year}-{month:02d}"


class OnsCrimeClient:
    def __init__(self, http_client: httpx.AsyncClient | None = None) -> None:
        self._client = http_client

    async def list_edition_uris(self) -> list[str]:
        """Edition page paths, newest first."""
        page = (await self._get(f"{DATASET_PATH}/data")).json()
        return [d["uri"] for d in page["datasets"]]

    async def get_edition(self, uri: str) -> CrimeEdition:
        page = (await self._get(f"{uri}/data")).json()
        files = [d["file"] for d in page["downloads"] if d["file"].endswith(".xlsx")]
        if not files:
            raise ValueError(f"no .xlsx download at {uri}")
        return CrimeEdition(
            period=period_label(page["description"]["edition"]), file_uri=f"{uri}/{files[0]}"
        )

    async def download(self, edition: CrimeEdition) -> bytes:
        return (await self._get("/file", {"uri": edition.file_uri})).content

    async def _get(self, path: str, params: dict[str, str] | None = None) -> httpx.Response:
        if self._client is not None:
            response = await self._client.get(f"{ONS_HOST}{path}", params=params)
        else:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                response = await client.get(f"{ONS_HOST}{path}", params=params)
        response.raise_for_status()
        return response
