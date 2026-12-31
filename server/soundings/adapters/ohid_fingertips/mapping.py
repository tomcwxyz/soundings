"""Loads catalogue/fingertips-mapping.yaml: which Fingertips series is which indicator."""

from pathlib import Path

import yaml
from pydantic import BaseModel

DEFAULT_MAPPING_PATH = Path(__file__).resolve().parents[4] / "catalogue" / "fingertips-mapping.yaml"


class FingertipsMapping(BaseModel):
    indicator_key: str
    indicator_id: int
    name: str  # as Fingertips gives it, to be sure the ID is the right one
    sex: str
    age: str
    divide_by: float = 1
    # False if nothing is published for districts inside a county.
    districts: bool = True


def load_fingertips_mapping(path: Path | None = None) -> list[FingertipsMapping]:
    raw = yaml.safe_load((path or DEFAULT_MAPPING_PATH).read_text())
    return [FingertipsMapping(**m) for m in raw["mappings"]]
