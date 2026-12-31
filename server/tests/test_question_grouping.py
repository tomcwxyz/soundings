"""Grouping and ranking are the heart of the question bank."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from soundings.question_bank.grouping import BankedQuestion, group_questions, rank_groups

PLACES = ["Leeds", "Kingston upon Hull, City of", "Reading", "York", "North Yorkshire"]
_START = datetime(2026, 1, 1, tzinfo=UTC)


def _ask(n: int, text: str, asker: str = "", **kwargs: object) -> BankedQuestion:
    return BankedQuestion(
        id=UUID(int=n),
        asked_at=_START + timedelta(hours=n),
        asker=asker or f"person-{n}",
        text=text,
        **kwargs,  # type: ignore[arg-type]
    )


def _texts(questions: list[BankedQuestion]) -> list[list[str]]:
    return [[q.text for q in g.members] for g in group_questions(questions, place_names=PLACES)]


def test_same_need_in_different_places_is_one_group() -> None:
    asked = [
        "How many food banks are there in Leeds?",
        "Where are the food banks in Reading?",
        "food bank near me",
        "What is child poverty like in Leeds?",
        "Child poverty in North Yorkshire",
    ]
    assert _texts([_ask(i, t) for i, t in enumerate(asked)]) == [asked[:3], asked[3:]]


def test_sharing_only_a_place_or_one_word_is_not_enough() -> None:
    asked = [
        "How many food banks are there in Leeds?",
        "How many schools are there in Leeds?",
        "Who are the biggest food manufacturers in Leeds?",
    ]
    assert len(_texts([_ask(i, t) for i, t in enumerate(asked)])) == 3


def test_a_place_name_that_is_also_a_word_keeps_its_meaning() -> None:
    asked = ["What are reading levels in Reading?", "What are the reading levels in Leeds?"]
    assert len(_texts([_ask(i, t) for i, t in enumerate(asked)])) == 1


def test_places_typed_in_lower_case_are_recognised_from_the_answer() -> None:
    questions = [_ask(1, "loneliness in leeds", places=("Leeds",)), _ask(2, "Loneliness in York")]
    assert len(_texts(questions)) == 1


def test_general_questions_about_places_form_one_group() -> None:
    asked = ["Tell me about Leeds", "Summarise York", "Life expectancy in Leeds"]
    assert _texts([_ask(i, t) for i, t in enumerate(asked)]) == [asked[:2], asked[2:]]


def test_groups_do_not_drift_from_their_first_question() -> None:
    asked = ["alpha beta gamma", "alpha beta gamma delta", "beta gamma delta epsilon"]
    assert _texts([_ask(i, t) for i, t in enumerate(asked)]) == [asked[:2], asked[2:]]


def test_common_counts_people_not_repeats() -> None:
    groups = group_questions(
        [_ask(i, "Bus services?", asker="same person") for i in range(5)]
        + [_ask(10, "Youth work?"), _ask(11, "Youth work?")]
    )
    ranked = rank_groups(groups, "common")
    assert [(g.example.text, g.people) for g in ranked] == [
        ("Youth work?", 2),
        ("Bus services?", 1),
    ]


def test_important_puts_support_first_then_spread_of_places() -> None:
    groups = group_questions(
        [
            _ask(1, "Bus services?"),
            _ask(2, "Bus services?"),
            _ask(3, "Bus services?"),
            _ask(4, "Youth work?", places=("Leeds",)),
            _ask(5, "Youth work?", places=("York",)),
            _ask(6, "Damp housing?", supporters=frozenset({"a", "b"})),
        ]
    )
    ranked = rank_groups(groups, "important")
    assert [g.example.text for g in ranked] == ["Damp housing?", "Youth work?", "Bus services?"]


def test_unanswered_only_lists_questions_without_a_full_answer() -> None:
    groups = group_questions(
        [
            _ask(1, "Bus services?", status="no_data"),
            _ask(2, "Damp housing?", status="partial"),
            _ask(3, "Damp housing?", status="no_data"),
            _ask(4, "Youth work?"),
        ]
    )
    ranked = rank_groups(groups, "unanswered")
    assert [(g.example.text, g.people_unanswered) for g in ranked] == [
        ("Damp housing?", 2),
        ("Bus services?", 1),
    ]


def test_someone_supporting_two_wordings_counts_once() -> None:
    [group] = group_questions(
        [
            _ask(1, "Bus services?", supporters=frozenset({"a"})),
            _ask(2, "Bus service?", supporters=frozenset({"a", "b"})),
        ]
    )
    assert len(group.supporters) == 2


def test_example_is_the_most_used_wording() -> None:
    [group] = group_questions(
        [_ask(1, "Damp housing?"), _ask(2, "damp housing?"), _ask(3, "Is housing damp?")]
    )
    assert group.example.text == "damp housing?"
