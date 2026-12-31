"""Only structured tool inputs may enter the question bank."""

from soundings.capture.tool_inputs import structured_tool_inputs


def test_free_text_inputs_are_dropped() -> None:
    assert (
        structured_tool_inputs(
            {
                "query": "My neighbour Margaret needs debt advice",
                "nl_question": "same again",
                "keywords": ["Margaret"],
                "activity_filter": ["debt"],
                "funder": "Someone",
                "recipient": "Someone else",
                "conversation_id": "abc",
            }
        )
        == {}
    )


def test_structured_inputs_are_kept() -> None:
    inputs = {
        "place_id": "ltla24:E08000035",
        "indicators": ["population.total"],
        "period": "Oct 2023-Sep 2024",
        "limit": 5,
        "funded_only": True,
    }
    assert structured_tool_inputs(inputs) == inputs


def test_unknown_inputs_are_dropped() -> None:
    assert structured_tool_inputs({"a_future_notes_field": "Margaret"}) == {}


def test_text_smuggled_into_a_structured_field_is_dropped() -> None:
    """Rejected requests are captured too, so values are checked as well as names."""
    assert structured_tool_inputs(
        {
            "place_id": "My neighbour Margaret needs debt advice, what help is near her?",
            "indicators": ["population.total", "Margaret Thornton, 12 High St"],
            "period": {"note": "Margaret"},
        }
    ) == {"indicators": ["population.total"]}


def test_missing_or_malformed_inputs_are_empty() -> None:
    assert structured_tool_inputs(None) == {}
    assert structured_tool_inputs(["x"]) == {}


def test_neighbourhood_ids_are_dropped() -> None:
    """A postcode lookup resolves to a neighbourhood, which is close to home."""
    assert structured_tool_inputs({"place_id": "lsoa21:E01012018"}) == {}
    assert structured_tool_inputs({"place_ids": ["dz22:S01006506", "ltla24:S12000033"]}) == {
        "place_ids": ["ltla24:S12000033"]
    }
