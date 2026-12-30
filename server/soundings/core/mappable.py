"""Which indicators can colour a map.

These have figures stored for every area. Others are looked up live, one place at a
time (infrastructure.* counts, air quality), so a map of them would be mostly blank.
The Ask prompt describes the same list in words: keep the two in step.
"""

_MAPPABLE_PREFIXES = (
    "crime.",
    "deprivation.",
    "economy.active_companies_",
    "economy.new_incorporations_12m",
    "environment.greenspace.",
    "food.ppfi.",
    "health.",
    "housing.",
    "population.",
)


def is_mappable(indicator_key: str) -> bool:
    return indicator_key.startswith(_MAPPABLE_PREFIXES)
