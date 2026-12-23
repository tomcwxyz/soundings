from pathlib import Path

from soundings.adapters.nomis.mapping import load_nomis_mapping
from soundings.catalogue.models import load_indicators_yaml

REPO = Path(__file__).resolve().parent.parent.parent
NOMIS_YAML = REPO / "catalogue" / "nomis-mapping.yaml"
INDICATORS_YAML = REPO / "catalogue" / "indicators.yaml"


def test_nomis_mapping_loads_and_references_known_indicators() -> None:
    mappings = load_nomis_mapping(NOMIS_YAML)
    indicator_keys = {ind.key for ind in load_indicators_yaml(INDICATORS_YAML)}
    assert len(mappings) > 0
    for m in mappings:
        assert m.indicator_key in indicator_keys, (
            f"nomis mapping references unknown indicator {m.indicator_key}"
        )
        assert m.dataset_id.startswith("NM_")


def test_nomis_mapping_covers_population_total() -> None:
    mappings = {m.indicator_key: m for m in load_nomis_mapping(NOMIS_YAML)}
    assert "population.total" in mappings
    assert mappings["population.total"].source_id == "ons.mid_year_estimates"


# Codes checked against the Nomis API on 2026-12-23. A wrong code still returns
# a number, so pin what each one means.
def test_nomis_codes_measure_what_the_labels_say() -> None:
    mappings = {m.indicator_key: m for m in load_nomis_mapping(NOMIS_YAML)}

    unemployment = mappings["economy.unemployment_rate"]
    assert unemployment.extra_params["variable"] == "83"  # aged 16+, not 16-64

    pay = mappings["economy.median_pay_resident"]
    assert pay.extra_params == {"sex": "8", "item": "2", "pay": "1"}  # full-time, median, weekly

    under_18 = mappings["population.age_structure.under_18"]
    assert under_18.extra_params["c_age"] == "101...118"  # single years 0 to 17
    assert under_18.computation == "sum"

    density = mappings["population.density"]
    assert (density.source_id, density.dataset_id) == ("ons.census2021", "NM_2026_1")


def test_indicators_without_a_sound_source_stay_withdrawn() -> None:
    mapped = {m.indicator_key for m in load_nomis_mapping(NOMIS_YAML)}
    listed = {ind.key for ind in load_indicators_yaml(INDICATORS_YAML)}
    assert "housing.affordability_ratio" not in mapped | listed
    assert not [key for key in listed if key.startswith("crime.")]


def test_live_survey_units_match_the_catalogue() -> None:
    units = {ind.key: ind.unit for ind in load_indicators_yaml(INDICATORS_YAML)}
    for m in load_nomis_mapping(NOMIS_YAML):
        if m.source_id == "ons.aps":
            assert m.unit == units[m.indicator_key]


def test_nomis_mapping_uses_the_source_the_catalogue_names() -> None:
    sources = {ind.key: ind.source_id for ind in load_indicators_yaml(INDICATORS_YAML)}
    for m in load_nomis_mapping(NOMIS_YAML):
        assert m.source_id == sources[m.indicator_key]
