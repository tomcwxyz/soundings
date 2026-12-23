"""Group similar questions and rank them.

"How many food banks are there in Leeds?" and "Where are the food banks in
Hull?" express the same need. Place names, filler words and plurals are removed
and questions that share most of their remaining words are grouped. This is
deliberately simple: no model is involved, so the result is repeatable and
anyone can check why two questions were put together.

There is no hidden score. Each view is ordered by counts that are shown:

- common: how many different people asked
- important: how many people said it matters to them, then how many places it
  was asked about, then how many people asked
- unanswered: how many people asked and did not get a full answer
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

View = Literal["common", "important", "unanswered"]

# Two questions are grouped when they share at least this part of their words.
SIMILARITY = 0.6

UNMET_STATUSES = frozenset({"no_data", "partial"})

_WORD = re.compile(r"[a-z0-9]+")
_REDACTION = re.compile(r"\[redacted [a-z]+\]")
_FILLER = frozenset(
    """
    a about all am an and any are area areas around as at be been being between by can city
    compare compared could council data did do does doing find for from get give had has have
    help here how i if in into is it its know like list local look many map me more most much
    my near need neighbourhood neighbourhoods number of on or our out over people place places
    please rate rates region should show some summarise summary tell than that the their them
    there these they this those to town uk us was we were what when where which who why will
    with within would you your
    """.split()
)


@dataclass(frozen=True)
class BankedQuestion:
    id: UUID
    asked_at: datetime
    asker: str
    text: str
    places: tuple[str, ...] = ()
    indicators: tuple[str, ...] = ()
    status: str = "ok"
    supporters: frozenset[str] = frozenset()


@dataclass
class QuestionGroup:
    members: list[BankedQuestion] = field(default_factory=list)

    @property
    def example(self) -> BankedQuestion:
        """The wording used most often; the latest use of it if there's a tie."""
        counts = Counter(q.text.casefold() for q in self.members)
        return max(self.members, key=lambda q: (counts[q.text.casefold()], q.asked_at, q.id))

    @property
    def people(self) -> int:
        return len({q.asker for q in self.members})

    @property
    def people_unanswered(self) -> int:
        return len({q.asker for q in self.members if q.status in UNMET_STATUSES})

    @property
    def supporters(self) -> frozenset[str]:
        return frozenset().union(*(q.supporters for q in self.members))

    @property
    def places(self) -> list[str]:
        """Most asked about first."""
        return _by_frequency(place for q in self.members for place in q.places)

    @property
    def indicators(self) -> list[str]:
        return _by_frequency(key for q in self.members for key in q.indicators)

    @property
    def last_asked(self) -> datetime:
        return max(q.asked_at for q in self.members)


def _by_frequency(values: Iterable[str]) -> list[str]:
    counts = Counter(values)
    return sorted(counts, key=lambda value: (-counts[value], value))


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def key_words(
    text: str, *, place_names: re.Pattern[str] | None = None, own_places: Sequence[str] = ()
) -> frozenset[str]:
    """The words that say what a question is about, without where it is about."""
    if place_names is not None:
        text = place_names.sub(" ", text)
    text = _REDACTION.sub(" ", text.casefold())
    for place in own_places:
        text = re.sub(rf"\b{re.escape(place.casefold())}\b", " ", text)
    text = text.replace("'", "").replace("\u2019", "")
    return frozenset(_singular(w) for w in _WORD.findall(text) if w not in _FILLER)


def place_name_pattern(names: Iterable[str]) -> re.Pattern[str] | None:
    """Match any place name as written, longest first.

    Case matters: "reading levels in Reading" is a question about reading.
    """
    ordered = sorted({n for n in names if n}, key=lambda n: (-len(n), n))
    if not ordered:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(n) for n in ordered) + r")\b")


def group_questions(
    questions: Iterable[BankedQuestion], *, place_names: Iterable[str] = ()
) -> list[QuestionGroup]:
    """Put each question, oldest first, in the most similar existing group.

    Similarity is measured against the group's first question, so a group cannot
    drift from one subject to another as it grows.
    """
    pattern = place_name_pattern(place_names)
    ordered = sorted(questions, key=lambda q: (q.asked_at, q.id))
    subjects_asked = [key_words(q.text, place_names=pattern, own_places=q.places) for q in ordered]
    frequency = Counter(word for words in subjects_asked for word in words)

    groups: list[QuestionGroup] = []
    subjects: list[frozenset[str]] = []
    groups_by_word: dict[str, list[int]] = {}
    group_by_subject: dict[frozenset[str], int] = {}

    for question, words in zip(ordered, subjects_asked, strict=True):
        match = group_by_subject.get(words)
        if match is None:
            # A similar group must share at least `needed` words, so it must share
            # one of the rarest few. Looking only those up keeps this fast.
            needed = math.ceil(SIMILARITY * len(words))
            rarest = sorted(words, key=lambda w: (frequency[w], w))[: len(words) - needed + 1]
            candidates = sorted({i for word in rarest for i in groups_by_word.get(word, ())})
            best = 0.0
            for index in candidates:
                similarity = len(words & subjects[index]) / len(words | subjects[index])
                if similarity >= SIMILARITY and similarity > best:
                    match, best = index, similarity
        if match is None:
            match = len(groups)
            groups.append(QuestionGroup())
            subjects.append(words)
            for word in words:
                groups_by_word.setdefault(word, []).append(match)
        group_by_subject.setdefault(words, match)
        groups[match].members.append(question)
    return groups


def rank_groups(groups: Iterable[QuestionGroup], view: View) -> list[QuestionGroup]:
    if view == "unanswered":
        groups = [g for g in groups if g.people_unanswered]

    def order(group: QuestionGroup) -> tuple[int | datetime, ...]:
        if view == "important":
            return (len(group.supporters), len(group.places), group.people, group.last_asked)
        if view == "unanswered":
            return (group.people_unanswered, len(group.supporters), group.last_asked)
        return (group.people, len(group.supporters), group.last_asked)

    return sorted(groups, key=order, reverse=True)
