"""Live test for ohid.fingertips against the real service.

Marker `live` — runs nightly, not in PR CI. A renamed or reused indicator, or a
changed download, fails here before a load does.
"""

import pytest

from soundings.adapters.ohid_fingertips.client import COUNTIES_AND_UNITARIES, FingertipsClient
from soundings.adapters.ohid_fingertips.loader import read_figures
from soundings.adapters.ohid_fingertips.mapping import load_fingertips_mapping

pytestmark = pytest.mark.live

PLAUSIBLE = {
    "health.life_expectancy": (70, 90),
    "health.healthy_life_expectancy": (45, 75),
    "health.under_75_mortality": (60, 400),
    "health.smoking_prevalence": (0.02, 0.35),
}


@pytest.mark.parametrize(
    "indicator_id", sorted({m.indicator_id for m in load_fingertips_mapping()})
)
async def test_figures_for_stockton_are_plausible(indicator_id: int) -> None:
    mappings = [m for m in load_fingertips_mapping() if m.indicator_id == indicator_id]
    content = await FingertipsClient().download(indicator_id, COUNTIES_AND_UNITARIES)
    figures = [f for f in read_figures(content, mappings) if f.code == "E06000004"]
    assert {f.key for f in figures} == {m.indicator_key for m in mappings}
    for figure in figures:
        low, high = next(v for k, v in PLAUSIBLE.items() if figure.key.startswith(k))
        assert low < figure.value < high, figure
