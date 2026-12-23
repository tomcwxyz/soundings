"""Finds places by name.

Results are ranked by how the name matches, because spelling similarity alone
puts "Hull Road" above "Kingston upon Hull, City of". Everyday names that share
nothing with the official one come from `catalogue/place_aliases.yaml`.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

ALIASES_PATH = Path(__file__).resolve().parents[3] / "catalogue" / "place_aliases.yaml"

# At or above this the name itself matched. Below, it's a partial or similar name.
GOOD_MATCH = 0.9
# A town, or an area of several councils: the result is not quite what was asked for.
PART_MATCH = 0.93
# At or above this, the whole of what was typed is in the name.
WHOLE_WORD_MATCH = 0.75

_WRAPPERS = re.compile(
    r"^(?:(?:london |royal |metropolitan )*borough of|city of|county of|district of) "
    r"|(?: (?:city|county|(?:metropolitan )?borough|(?:metropolitan )?district))?"
    r" (?:council|local authority)$"
    r"| (?:city|county|borough|district)$"
)


def normalise(name: str) -> str:
    """Must give the same result as geography.search_name() (migration 0022)."""
    decomposed = unicodedata.normalize("NFD", name.lower())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    plain = re.sub("['.\u2019]", "", plain).replace("&", " and ")
    words = re.sub(r"[^a-z0-9]+", " ", plain).split()
    return " ".join("st" if w == "saint" else w for w in words if w != "the")


@dataclass(frozen=True)
class Aliases:
    same: dict[str, list[str]]
    inside: dict[str, list[str]]
    covers: dict[str, list[str]]
    spelling: dict[str, str]  # as written in the file, for notes


@lru_cache(maxsize=1)
def load_aliases() -> Aliases:
    data = yaml.safe_load(ALIASES_PATH.read_text(encoding="utf-8"))

    spelling: dict[str, str] = {normalise(name): name for name in data["covers"]}

    def by_name(section: str) -> dict[str, list[str]]:
        codes: defaultdict[str, list[str]] = defaultdict(list)
        for code, names in data[section].items():
            for name in names:
                codes[normalise(name)].append(code)
                spelling.setdefault(normalise(name), name)
        return dict(codes)

    return Aliases(
        same=by_name("same"),
        inside=by_name("inside"),
        covers={normalise(name): codes for name, codes in data["covers"].items()},
        spelling=spelling,
    )


@dataclass(frozen=True)
class NameMatch:
    place_id: str
    confidence: float
    # The place it's in, to tell apart places with the same name.
    within: str | None
    # Set when the result isn't quite what was typed, e.g. the council a town is in.
    note: str | None


# "Major" places are the ones people usually mean, so a council starting with
# "Kingston" beats a ward called just that.
_SEARCH = """
WITH candidate AS (
    SELECT p.id, p.code, p.name, p.type, p.search_name AS s,
           p.type ~ '^(ltla24|utla24|region|country|gss_(e0[6-9]|e10|w06|s12|n09))$' AS major
    FROM geography.place p
    WHERE (p.valid_from IS NULL OR p.valid_from <= :on)
      AND (p.valid_to IS NULL OR p.valid_to > :on)
      AND CASE
        WHEN CAST(:types AS text[]) IS NOT NULL THEN p.type = ANY(CAST(:types AS text[]))
        -- "Hackney 001A": thousands of these would crowd out everything else.
        ELSE :q ~ '[0-9]' OR p.type NOT IN ('lsoa21', 'msoa21', 'dz22')
      END
      AND (
        CAST(:context AS text) IS NULL
        OR EXISTS (
            SELECT 1 FROM geography.current_place_hierarchy h
            JOIN geography.place parent ON parent.id = h.parent_id
            WHERE h.child_id = p.id
              AND ' ' || parent.search_name || ' ' LIKE '% ' || :context || ' %'
        )
      )
), scored AS (
    SELECT *, CASE
        WHEN major AND code = ANY(CAST(:same AS text[])) THEN 1.0
        WHEN s = :q THEN CASE WHEN major THEN 1.0 ELSE 0.9 END
        WHEN s LIKE :q || ' %' THEN CASE WHEN major THEN 0.95 ELSE 0.8 END
        WHEN major AND code = ANY(CAST(:part AS text[])) THEN CAST(:part_score AS float8)
        WHEN s || ' ' LIKE '% ' || :q || ' %' THEN CASE WHEN major THEN 0.92 ELSE 0.75 END
        WHEN ' ' || s LIKE '% ' || :q || '%' THEN CASE WHEN major THEN 0.85 ELSE 0.7 END
        WHEN major AND ' ' || :q || ' ' LIKE '% ' || s || ' %' THEN 0.75
        WHEN similarity(s, :q) >= 0.35
            THEN similarity(s, :q) * CASE WHEN major THEN 0.7 ELSE 0.65 END
    END AS score
    FROM candidate
), best AS (
    -- Many councils are held twice, as a lower and an upper tier.
    SELECT DISTINCT ON (CASE WHEN CAST(:types AS text[]) IS NULL THEN code ELSE id END) *,
           coalesce(array_position(
               ARRAY['ltla24', 'utla24', 'region', 'country', 'westminster_constituency_24',
                     'ward24', 'msoa21', 'lsoa21'],
               type::text
           ), 9) AS type_order
    FROM scored WHERE score IS NOT NULL
    ORDER BY CASE WHEN CAST(:types AS text[]) IS NULL THEN code ELSE id END,
             type_order, score DESC
)
SELECT best.id, best.code, best.name, best.score, (
    SELECT parent.name FROM geography.current_place_hierarchy h
    JOIN geography.place parent ON parent.id = h.parent_id
    WHERE h.child_id = best.id AND parent.code <> best.code
      AND parent.type IN ('ltla24', 'region', 'country')
    ORDER BY array_position(ARRAY['ltla24', 'region', 'country'], parent.type::text), parent.name
    LIMIT 1
) AS within
FROM best
ORDER BY score DESC, type_order, length(s), name, id
LIMIT :limit
"""


async def search_places(
    conn: AsyncConnection,
    query: str,
    *,
    types: list[str] | None,
    limit: int,
    as_of: date | None,
) -> list[NameMatch]:
    """Best matches for a name, trying simpler forms of it until one is good."""
    best: list[NameMatch] = []
    for name, context in _forms(query):
        found = await _search(conn, name, context, types, limit, as_of)
        # They said where it is, so the better-known Newport is not what they meant.
        if context and found and found[0].confidence >= WHOLE_WORD_MATCH:
            return found
        if found and (not best or found[0].confidence > best[0].confidence):
            best = found
        if best and best[0].confidence >= GOOD_MATCH:
            break
    return best


def _forms(query: str) -> list[tuple[str, str | None]]:
    """(name, place it must be in) to try, most literal first."""
    forms: list[tuple[str, str | None]] = []

    def add(typed: str, context: str | None = None) -> None:
        name = normalise(typed)
        for form in (name, _WRAPPERS.sub("", name)):
            if form and (form, context) not in forms:
                forms.append((form, context))

    add(query)
    # "Newport, Isle of Wight"
    first, comma, rest = query.partition(",")
    if comma and normalise(rest):
        add(first, normalise(rest))
        add(first)
    return forms


async def _search(
    conn: AsyncConnection,
    name: str,
    context: str | None,
    types: list[str] | None,
    limit: int,
    as_of: date | None,
) -> list[NameMatch]:
    aliases = load_aliases()
    # Today's towns and groupings say nothing about past boundaries.
    inside = aliases.inside.get(name, []) if as_of is None else []
    covers = aliases.covers.get(name, []) if as_of is None else []
    params: dict[str, Any] = {
        "q": name,
        "on": as_of or date.today(),
        "types": types or None,
        "context": context,
        "same": aliases.same.get(name, []),
        "part": inside + covers,
        "part_score": PART_MATCH,
        "limit": limit,
    }
    rows = (await conn.execute(text(_SEARCH), params)).all()

    def note(row: Any) -> str | None:
        if float(row.score) != PART_MATCH:
            return None
        typed = aliases.spelling[name]
        if row.code in covers:
            return f"{typed} is made up of {len(covers)} councils, including {row.name}."
        return f"{typed} is in {row.name}. Figures are for the whole of {row.name}."

    return [NameMatch(r.id, float(r.score), r.within, note(r)) for r in rows]
