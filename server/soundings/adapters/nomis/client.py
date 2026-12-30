"""Async HTTP wrapper for the Nomis Open Data API.

https://www.nomisweb.co.uk/api/ — public, no auth required for indicator
data we use (Census 2021, Mid-Year Estimates). An optional `NOMIS_API_KEY`
in the environment unlocks higher rate limits and is forwarded as the
`uid` query parameter.
"""

import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
from aiolimiter import AsyncLimiter

NOMIS_HOST = "https://www.nomisweb.co.uk/api/v01"

# Without a key, Nomis returns up to 25,000 rows. Ten years of 18 single ages
# is 180 rows a place, so this many places fit with room to spare.
PLACES_PER_REQUEST = 100


class NomisClient:
    def __init__(
        self,
        http_client: httpx.AsyncClient | None = None,
        *,
        rate_per_second: float = 2.0,
    ) -> None:
        self._client = http_client
        self._owns_client = http_client is None
        self._limiter = AsyncLimiter(max_rate=rate_per_second, time_period=1)

    async def get_observations(
        self,
        *,
        dataset_id: str,
        geography: str,
        measures: str | None = None,
        time: str | None = None,
        **extra: str,
    ) -> dict[str, Any]:
        params: dict[str, str] = {"geography": geography}
        if measures:
            params["measures"] = measures
        if time:
            params["time"] = time
        for k, v in extra.items():
            params[k] = v
        api_key = os.environ.get("NOMIS_API_KEY")
        if api_key:
            params["uid"] = api_key

        async with self._limiter:
            client = self._client or httpx.AsyncClient(timeout=30.0)
            try:
                response = await client.get(
                    f"{NOMIS_HOST}/dataset/{dataset_id}.data.json", params=params
                )
                response.raise_for_status()
                payload: dict[str, Any] = response.json()
            finally:
                if self._owns_client:
                    await client.aclose()
        return payload

    async def observations_by_batch(
        self, place_codes: list[str], *, dataset_id: str, **params: Any
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Observations for many places, fetched up to 100 places at a time.

        Nomis leaves out both places it doesn't know and those that would take
        the answer over its size limit, without saying so. Any that don't come
        back are asked for again, until a request brings back none of them.
        """
        for start in range(0, len(place_codes), PLACES_PER_REQUEST):
            waiting = place_codes[start : start + PLACES_PER_REQUEST]
            while waiting:
                payload = await self.get_observations(
                    dataset_id=dataset_id, geography=",".join(waiting), **params
                )
                obs: list[dict[str, Any]] = payload.get("obs", [])
                returned = {o.get("geography", {}).get("geogcode") for o in obs}
                if returned.isdisjoint(waiting):
                    break
                yield obs
                waiting = [code for code in waiting if code not in returned]
