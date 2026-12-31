"""Decide which tool inputs may be stored alongside a captured question.

Only structured inputs are kept: which place, indicator, period and options a
tool was asked for. Free text such as `query`, `keywords` or `recipient` is
dropped at every consent level. Under full consent the question itself is kept
once, in `natural_language_question`, which is the copy the sanitiser redacts.

This is an allowlist, so a new tool input stays out of the question bank until
someone decides it belongs here. Values are checked as well as names, because
requests the API goes on to reject are captured too.
"""

import re
from typing import Any

# Neighbourhood ids are left out: a postcode resolves to one, and next to a
# question it can point to somebody's home.
FINE_PLACE_TYPES = frozenset({"lsoa21", "msoa21", "dz11", "dz22", "iz22"})
_PLACE = re.compile(r"(?!(?:lsoa|msoa|oa|dz|iz)\d*:)[a-z0-9_]{1,24}:[A-Za-z0-9_]{1,20}")
_INDICATOR = re.compile(r"[a-z0-9_]{1,64}(?:\.[a-z0-9_]{1,64}){1,4}")
_OPTION = re.compile(r"[a-z0-9_]{1,32}")
# "2024", "2024-03-01", "2019/20", "Oct 2023-Sep 2024": must contain a year.
_PERIOD = re.compile(r"(?=.*\d{4})[A-Za-z0-9 /-]{4,24}")

_TEXT_PATTERNS: dict[str, re.Pattern[str]] = {
    "place_id": _PLACE,
    "place_ids": _PLACE,
    "context_place_ids": _PLACE,
    "indicator": _INDICATOR,
    "indicators": _INDICATOR,
    "indicator_key": _INDICATOR,
    "indicator_keys": _INDICATOR,
    "period": _PERIOD,
    "period_from": _PERIOD,
    "period_to": _PERIOD,
    "as_of": _PERIOD,
    "awarded_from": _PERIOD,
    "awarded_to": _PERIOD,
    "theme": _OPTION,
    "include": _OPTION,
    "geography_types": _OPTION,
    "child_type": _OPTION,
    "comparison_basis": _OPTION,
    "boundary_mode": _OPTION,
    "format": _OPTION,
    "sort_by": _OPTION,
}
_NUMERIC_KEYS = frozenset(
    {
        "limit",
        "offset",
        "funder_limit",
        "top_n",
        "year_from",
        "year_to",
        "amount_min",
        "amount_max",
        "funded_only",
        "refresh",
    }
)


def structured_tool_inputs(inputs: object) -> dict[str, Any]:
    """Return only the inputs that are safe to store and publish."""
    if not isinstance(inputs, dict):
        return {}
    kept: dict[str, Any] = {}
    for key, value in inputs.items():
        if key in _NUMERIC_KEYS and isinstance(value, bool | int | float):
            kept[key] = value
        elif pattern := _TEXT_PATTERNS.get(key):
            if isinstance(value, str) and pattern.fullmatch(value):
                kept[key] = value
            elif isinstance(value, list):
                items = [v for v in value if isinstance(v, str) and pattern.fullmatch(v)]
                if items:
                    kept[key] = items
    return kept
