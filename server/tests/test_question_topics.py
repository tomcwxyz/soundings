"""Which kinds of data are missing, by topic."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from soundings.question_bank.grouping import BankedQuestion, group_questions, rank_groups
from soundings.question_bank.topics import LABELS, OTHER, WORDS, gaps_by_topic, topic_of
from soundings.seed.themes import THEMES

_START = datetime(2026, 1, 1, tzinfo=UTC)


def _ask(n: int, text: str, asker: str = "", **kwargs: object) -> BankedQuestion:
    return BankedQuestion(
        id=UUID(int=n),
        asked_at=_START + timedelta(hours=n),
        asker=asker or f"person-{n}",
        text=text,
        **{"status": "no_data", **kwargs},  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("How long are waiting lists for council houses in Hull?", "housing"),
        ("How many families are in temporary accommodation?", "housing"),
        ("How many people sleep rough in Leeds? Is homelessness rising?", "housing"),
        ("How long do young people wait for mental health support?", "mental_health"),
        ("How easy is it to see a GP in Hull?", "health"),
        ("Is there an NHS dentist near me?", "health"),
        ("How many people sleep rough?", "housing"),
        ("How many people use food banks?", "food_insecurity"),
        ("Who qualifies for free school meals?", "food_insecurity"),
        ("How often do buses run on Sundays?", "transport"),
        ("Can older people get to hospital by bus?", "transport"),
        ("How much antisocial behaviour is there?", "crime"),
        ("Is it safe to walk home at night?", "crime"),
        ("How many children are in poverty in Leeds?", "money"),
        ("How many people are lonely?", "social_isolation"),
        ("Which areas have no broadband?", "digital_exclusion"),
        ("Where have refugees been housed?", "immigration_asylum"),
        ("How many unpaid carers are there?", "disability_care"),
        ("Is there enough childcare?", "children_families"),
        ("Which schools have the most absence?", "education"),
        ("Is unemployment going up?", "employment"),
        ("Will this street flood?", "climate_environment"),
        ("Which grants went to small organisations?", "local_support"),
        ("Is Leeds getting older?", "population"),
        ("How many people are in debt?", "debt"),
        ("How many Traveller families live here?", "population"),
        ("What is it like?", OTHER),
    ],
)
def test_questions_go_to_the_topic_a_person_would_choose(question: str, topic: str) -> None:
    assert topic_of(question) == topic


def test_a_place_name_is_not_a_topic() -> None:
    assert topic_of("What is it like in Forest Park?", ["Forest Park"]) == OTHER


def test_every_topic_has_words_and_every_theme_is_a_topic() -> None:
    assert WORDS.keys() == LABELS.keys() - {OTHER}
    assert {key for key, _, _ in THEMES} <= WORDS.keys()


def test_topics_count_each_person_and_place_left_without_an_answer() -> None:
    asked = [
        _ask(1, "How many bus services run at night?", "a", places=("Leeds",)),
        _ask(2, "How many potholes are there?", "a", places=("Leeds",)),
        _ask(3, "How many potholes are there?", "b", places=("York",)),
        # This person got an answer, so neither they nor their place is counted.
        _ask(4, "How many potholes are there?", "c", places=("Hull",), status="ok"),
        _ask(5, "How damp are rented homes?", "d", status="partial"),
        _ask(6, "What is it like?", "e"),
        _ask(7, "Tell me everything", "f"),
        _ask(8, "What is it like?", "g"),
        _ask(9, "Is unemployment going up?", "h", status="ok"),
    ]
    topics = gaps_by_topic(rank_groups(group_questions(asked), "unanswered"))

    assert [(t.key, t.people, len(t.places), len(t.groups)) for t in topics] == [
        ("transport", 2, 2, 2),
        ("housing", 1, 0, 1),
        # Last, though it has the most people: it says least about what is missing.
        (OTHER, 3, 0, len(topics[-1].groups)),
    ]


def test_similar_questions_share_a_topic() -> None:
    asked = [
        _ask(1, "Damp homes"),
        _ask(2, "Damp homes safety?"),
        _ask(3, "Damp homes"),
    ]
    [topic] = gaps_by_topic(group_questions(asked))
    assert topic.key == "housing"
