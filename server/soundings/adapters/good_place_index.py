"""Offline validation for the England Good Place Index release.

No database writes, network requests or public registration. Keep the original
workbook outside the repository. Published ranks (including ties) are preserved.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import math
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

SOURCE_ID = "lbf.good_place_index"
SOURCE_URL = "https://www.lloydsbankfoundation.org.uk/our-impact/good-place-index/"
SHEET = "GPI Data England"
EXPECTED_COUNT = 33_755
PREFIX = "external.gpi"
COLUMNS = {
    "Good Place Index (GPI) Score": f"{PREFIX}.overall_score",
    "Good Place Index (GPI) Rank": f"{PREFIX}.overall_rank",
    "Good Place Index (GPI) Decile": f"{PREFIX}.overall_decile",
}
for domain in ("Wellbeing", "Trusted Connections", "Resilience", "Agency", "Opportunities"):
    for measure in ("Score", "Rank"):
        COLUMNS[f"GPI {domain} Domain {measure}"] = (
            f"{PREFIX}.{domain.lower().replace(' ', '_')}_{measure.lower()}"
        )

CAVEATS = (
    "Published composite index developed by Lloyds Bank Foundation with OCSI.",
    "England LSOA 2021 only; ranks are relative to the English release.",
    "Higher scores, ranks and deciles represent weaker measured conditions.",
    "Mixed-vintage inputs and proxies; not direct observations of lived experience.",
    "Do not average ranks or deciles or infer unpublished higher-area scores.",
    "Not a definition of a good place adopted by Soundings.",
)


def candidate_indicators() -> list[dict[str, Any]]:
    """Draft catalogue entries; intentionally not part of the active seed."""
    return [
        {
            "key": key,
            "label": column,
            "description": (
                "Published Good Place Index measure; "
                "not an assessment by Soundings."
            ),
            "unit": key.rsplit("_", 1)[-1],
            "higher_is": "worse",
            "source_id": SOURCE_ID,
            "available_at": ["lsoa21"],
            "refresh_cadence": "static",
            "caveats": list(CAVEATS),
        }
        for column, key in COLUMNS.items()
    ]


def read_rows(path: Path) -> Iterator[dict[str, Any]]:
    """Read a publisher XLS or an exact CSV export of its data sheet."""
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            _validate_headers(reader.fieldnames or [])
            yield from reader
        return
    if path.suffix.lower() != ".xls":
        raise ValueError("Expected a .xls workbook or exact .csv sheet export")
    try:
        xlrd = importlib.import_module("xlrd")
    except ModuleNotFoundError as exc:
        raise RuntimeError("Install xlrd for legacy .xls input (see runbook)") from exc
    book = xlrd.open_workbook(str(path), on_demand=True)
    try:
        sheet = book.sheet_by_name(SHEET)
        headers = sheet.row_values(0)
        _validate_headers(headers)
        for index in range(1, sheet.nrows):
            yield dict(zip(headers, sheet.row_values(index), strict=True))
    finally:
        book.release_resources()


def _validate_headers(headers: list[str]) -> None:
    if len(headers) != len(set(headers)):
        raise ValueError("Duplicate workbook headers")
    missing = {"LSOA Code", *COLUMNS}.difference(headers)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")


def _number(raw: Any, key: str, row_count: int) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key}: missing or invalid number") from exc
    if not math.isfinite(value):
        raise ValueError(f"{key}: non-finite number")
    if key.endswith("_score"):
        if not 0 <= value <= 100:
            raise ValueError(f"{key}: score outside 0–100")
    else:
        upper = 10 if key.endswith("_decile") else row_count
        if not value.is_integer() or not 1 <= value <= upper:
            raise ValueError(f"{key}: invalid published rank or decile")
    return value


def extract(
    rows: Iterable[dict[str, Any]], *, expected_count: int = EXPECTED_COUNT
) -> Iterator[tuple[str, str, float]]:
    """Validate a complete release before yielding any values.

    Count and bounds are edition-specific. Never rerank, interpolate or
    silently omit an invalid row. Allow the publisher's tied ranks.
    """
    seen: set[str] = set()
    values: list[tuple[str, str, float]] = []
    for row in rows:
        code = str(row.get("LSOA Code", "")).strip()
        if not re.fullmatch(r"E010[0-9]{5}", code):
            raise ValueError(f"Invalid English LSOA code: {code!r}")
        if code in seen:
            raise ValueError(f"Duplicate LSOA: {code}")
        seen.add(code)
        for column, key in COLUMNS.items():
            try:
                value = _number(row.get(column), key, expected_count)
            except ValueError as exc:
                raise ValueError(f"{code}: {exc}") from exc
            values.append((f"lsoa21:{code}", key, value))
    if len(seen) != expected_count:
        raise ValueError(f"Expected {expected_count} LSOAs, found {len(seen)}")
    yield from values


def audit(path: Path) -> dict[str, Any]:
    """Return counts and provenance, never individual neighbourhood data."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    counts = dict.fromkeys(COLUMNS.values(), 0)
    for _, key, _ in extract(read_rows(path)):
        counts[key] += 1
    return {
        "source_id": SOURCE_ID,
        "dataset_url": SOURCE_URL,
        "sha256": digest,
        "geography": "lsoa21",
        "country": "England",
        "neighbourhoods": EXPECTED_COUNT,
        "indicator_counts": counts,
        "values": sum(counts.values()),
        "licence_status": "unconfirmed",
        "publicly_enabled": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.path), indent=2))


if __name__ == "__main__":
    main()
