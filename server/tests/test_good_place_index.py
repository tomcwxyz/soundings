"""Synthetic fixtures only; publisher data stays out of the public repo."""

from pathlib import Path

import pytest

from soundings.adapters.good_place_index import (
    COLUMNS,
    PREFIX,
    audit,
    candidate_indicators,
    extract,
)


def make_row(code: str, rank: float = 1.0) -> dict[str, str | float]:
    return {
        "LSOA Code": code,
        **{
            column: rank if key.endswith("_rank") else 1.0
            for column, key in COLUMNS.items()
        },
    }


def test_preserves_published_values_and_tied_ranks():
    rows = [make_row("E01000001"), make_row("E01000002")]
    values = list(extract(rows, expected_count=2))
    assert len(values) == 26
    assert ("lsoa21:E01000001", f"{PREFIX}.overall_rank", 1.0) in values
    assert ("lsoa21:E01000002", f"{PREFIX}.overall_rank", 1.0) in values


@pytest.mark.parametrize("code", ["W01000001", "E02000001", "", "E010ABC01"])
def test_rejects_wrong_geography(code: str):
    with pytest.raises(ValueError, match="Invalid English LSOA"):
        list(extract([make_row(code)], expected_count=1))


def test_duplicate_and_incomplete_coverage_fail():
    row = make_row("E01000001")
    with pytest.raises(ValueError, match="Duplicate LSOA"):
        list(extract([row, row], expected_count=2))
    with pytest.raises(ValueError, match="Expected 2 LSOAs"):
        list(extract([row], expected_count=2))


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("Good Place Index (GPI) Score", "nan"),
        ("Good Place Index (GPI) Score", 101.0),
        ("Good Place Index (GPI) Rank", 1.5),
        ("Good Place Index (GPI) Rank", 3.0),
        ("Good Place Index (GPI) Decile", 0.0),
        ("Good Place Index (GPI) Decile", 11.0),
        ("GPI Agency Domain Score", ""),
    ],
)
def test_rejects_invalid_values(column: str, value: str | float):
    row = make_row("E01000001")
    row[column] = value
    with pytest.raises(ValueError, match="E01000001"):
        list(extract([row], expected_count=2))


def test_candidate_catalogue_is_neighbourhood_only_and_higher_is_worse():
    entries = candidate_indicators()
    assert len(entries) == 13
    assert {entry["key"] for entry in entries} == set(COLUMNS.values())
    assert all(entry["available_at"] == ["lsoa21"] for entry in entries)
    assert all(entry["higher_is"] == "worse" for entry in entries)


def test_audit_rejects_missing_headers(tmp_path: Path):
    path = tmp_path / "incomplete.csv"
    path.write_text("LSOA Code\nE01000001\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing columns"):
        audit(path)
