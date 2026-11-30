import pytest

from app.assistant.cards import card_for, refresh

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


PROPOSAL_CARD = {"kind": "trip_proposal", "proposal_id": "p1", "status": "pending"}


PROPOSE_TOOLS = ["propose_trip", "propose_flight_change", "propose_trip_cancellation"]


@pytest.mark.parametrize("tool_name", PROPOSE_TOOLS)
def test_a_proposal_that_was_made_becomes_its_proposal_card(tool_name):
    assert card_for(tool_name, {"status": "proposed", "proposal": PROPOSAL_CARD}) == PROPOSAL_CARD


@pytest.mark.parametrize("tool_name", PROPOSE_TOOLS)
@pytest.mark.parametrize("content", [{"status": "needs_reason", "violations": []}, {"status": "blocked", "violations": []}, "x"])
def test_a_proposal_that_was_not_made_has_no_card(tool_name, content):
    assert card_for(tool_name, content) is None


class FakeBooking:
    """Answers card() from a dict of current cards, keyed by (user, proposal id)."""

    def __init__(self, current: dict) -> None:
        self.current = current

    def card(self, user_id, proposal_id):
        return self.current.get((user_id, proposal_id))


def test_refresh_replaces_each_proposal_card_with_its_current_state():
    picks = {"kind": "hotel_picks", "picks": PICKS}
    gone = {"kind": "trip_proposal", "proposal_id": "p2", "status": "pending"}
    confirmed = {**PROPOSAL_CARD, "status": "confirmed"}
    booking = FakeBooking({("web:u1", "p1"): confirmed, ("web:other", "p2"): {"status": "cancelled"}})
    assert refresh([picks, PROPOSAL_CARD, gone], booking, "web:u1") == [picks, confirmed, gone]


TRIPS = [{"id": 2, "confirmation_code": "ABC123"}, {"id": 1, "confirmation_code": "XYZ789"}]
EXPENSES = {"expenses": [{"id": 1, "amount_cents": 17400}], "total_cents": 17400, "currency": "EUR"}


def test_my_trips_become_a_trips_card_and_my_expenses_an_expenses_card():
    assert card_for("get_my_trips", TRIPS) == {"kind": "trips", "trips": TRIPS}
    assert card_for("get_my_expenses", EXPENSES) == {"kind": "expenses", **EXPENSES}


@pytest.mark.parametrize(
    ("tool_name", "content"),
    [("get_my_trips", []), ("get_my_expenses", {"expenses": [], "total_cents": 0, "currency": None}), ("get_my_trips", "x")],
)
def test_no_trips_or_no_expenses_have_no_card(tool_name, content):
    assert card_for(tool_name, content) is None
