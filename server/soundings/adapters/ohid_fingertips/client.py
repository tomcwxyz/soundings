"""Downloads everything published for one Fingertips indicator, as CSV.

The API is open and needs no key. Open Government Licence v3.0.
"""

import httpx

FINGERTIPS_BASE = "https://fingertips.phe.org.uk/api"

DISTRICTS_AND_UNITARIES = 501
COUNTIES_AND_UNITARIES = 502
_REGIONS = 6
# A download can be 30 MB, and the service can take a minute to prepare it.
_TIMEOUT = 180.0


class FingertipsClient:
    def __init__(self, http_client: httpx.AsyncClient | None = None) -> None:
        self._client = http_client

    async def download(self, indicator_id: int, area_type_id: int) -> bytes:
        """Every year for these councils, and for regions and England."""
        url = f"{FINGERTIPS_BASE}/all_data/csv/by_indicator_id"
        params = {
            "indicator_ids": indicator_id,
            "child_area_type_id": area_type_id,
            "parent_area_type_id": _REGIONS,
        }
        if self._client is not None:
            response = await self._client.get(url, params=params)
        else:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                response = await client.get(url, params=params)
        response.raise_for_status()
        return response.content
