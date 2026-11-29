import pytest

from app.assistant.cards import card_for

PICKS = [{"label": "best_overall", "reason": "€296, nonstop, 4h 08m.", "offer": {"id": "f1"}}]


@pytest.mark.parametrize(
    ("tool_name", "kind"),
    [("search_flights", "flight_picks"), ("search_hotels", "hotel_picks")],
)
def test_a_search_result_becomes_a_card_of_its_kind(tool_name, kind):
    assert card_for(tool_name, PICKS) == {"kind": kind, "picks": PICKS}


def test_an_unknown_tool_has_no_card():
    assert card_for("book_flight", PICKS) is None


@pytest.mark.parametrize("content", ['Unknown location: "Atlantis".', {"picks": PICKS}, None])
def test_a_result_that_is_not_a_list_has_no_card(content):
    assert card_for("search_flights", content) is None
