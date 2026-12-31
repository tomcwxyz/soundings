"""StripSmallOrgNames — redact small organisations' names from free text.

Organisations with a reported annual income under
`sanitisation.small_org.income_threshold_gbp` can be identifiable in context.
`build_default_pipeline` loads their names from `data.organisation`.

There can be well over 100,000 names, so matching looks up runs of words in a
set instead of trying every name in turn. Many registered names are ordinary
phrases ("Youth Club"), and redacting those would ruin ordinary questions, so
single words and names made only of everyday words match only when written with
capitals. Names with a distinctive word match in any case.
"""

import re
from typing import Any

from soundings.capture.sanitisation.config import SanitisationConfig
from soundings.capture.sanitisation.fine_geography import FREE_TEXT_FIELDS
from soundings.capture.sanitisation.protocol import SanitisationResult

REDACTED_ORG = "[redacted org]"

_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")
# Longer registered names are matched on this many leading words.
_MAX_WORDS = 12
_EVERYDAY_WORDS = frozenset(
    """
    a action advice after age aid all and arts association bank care carers centre
    children childrens church club community day disability education elderly families
    family first food foodbank for friends fund green group groups hall health help home
    homes hope hospital house in learning library life living local memorial men mens
    mental mission museum music neighbourhood new nursery of older open our out park
    parents parish partnership people peoples play playgroup pre preschool project
    projects reach relief residents safe scheme school schools senior service services
    shed society sports support the theatre to together town trust village voluntary
    welfare women womens work young youth
    """.split()
)


class StripSmallOrgNames:
    name = "strip_small_orgs"

    def __init__(self, small_org_names: list[str]) -> None:
        self._names: set[str] = set()
        self._longest = 0
        for name in small_org_names:
            words = [_normalise(m.group()) for m in _WORD.finditer(name)][:_MAX_WORDS]
            if words:
                self._names.add(" ".join(words))
                self._longest = max(self._longest, len(words))

    def apply(self, payload: dict[str, Any], config: SanitisationConfig) -> SanitisationResult:
        del config  # threshold lookup happens at list-construction time
        if not self._names:
            return SanitisationResult(payload=payload)

        fires = 0
        fields_changed: set[str] = set()
        new_payload: dict[str, Any] = dict(payload)

        for field_name in FREE_TEXT_FIELDS:
            value = payload.get(field_name)
            if not isinstance(value, str) or not value:
                continue
            new_value, fired = self._strip(value)
            if fired:
                new_payload[field_name] = new_value
                fires += fired
                fields_changed.add(field_name)

        return SanitisationResult(payload=new_payload, fields_changed=fields_changed, fires=fires)

    def _strip(self, text: str) -> tuple[str, int]:
        matches = list(_WORD.finditer(text))
        words = [_normalise(m.group()) for m in matches]
        pieces: list[str] = []
        copied_to = 0
        fires = 0
        start = 0
        while start < len(words):
            # Longest first, so "Stockton Foodbank Trust" beats "Stockton Foodbank".
            for length in range(min(self._longest, len(words) - start), 0, -1):
                span = matches[start : start + length]
                if " ".join(words[start : start + length]) in self._names and _is_name(
                    [m.group() for m in span]
                ):
                    pieces += [text[copied_to : span[0].start()], REDACTED_ORG]
                    copied_to = span[-1].end()
                    fires += 1
                    start += length
                    break
            else:
                start += 1
        pieces.append(text[copied_to:])
        return "".join(pieces), fires


def _normalise(word: str) -> str:
    return word.lower().replace("'", "").replace("\u2019", "")


def _is_name(written: list[str]) -> bool:
    """Tell "the Youth Club" (a name) from "a youth club" (a thing)."""
    normalised = [_normalise(word) for word in written]
    distinctive = len(written) > 1 and any(w not in _EVERYDAY_WORDS for w in normalised)
    return distinctive or (written[0][0].isupper() and written[-1][0].isupper())
