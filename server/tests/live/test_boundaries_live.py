"""Live test that ONS still offers every boundary layer Soundings loads.

Marker `live` — runs nightly, not in PR CI. ONS renames layers, or closes public
access to them; see `docs/adr/0001-geography-data-sources.md` for what to do.
"""

import httpx
import pytest

from soundings.adapters.ons_geography.arcgis import feature_rows
from soundings.adapters.ons_geography.endpoints import BOUNDARY_LAYERS

pytestmark = pytest.mark.live


@pytest.mark.parametrize("place_type", sorted(BOUNDARY_LAYERS))
async def test_layer_is_open_and_has_the_fields_we_read(place_type: str) -> None:
    layer = BOUNDARY_LAYERS[place_type]
    params = {
        "where": "1=1",
        "outFields": f"{layer.code_field},{layer.name_field}",
        "outSR": "4326",
        "resultRecordCount": "1",
        "f": "geojson",
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.get(f"{layer.feature_url}/query", params=params)
    response.raise_for_status()
    [feature] = feature_rows(response.json())
    assert feature["geometry"]
    assert feature["properties"][layer.code_field]
    assert feature["properties"][layer.name_field]
