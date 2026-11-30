from datetime import UTC, date, datetime

import pytest

from app.assistant.decisions import decide
from app.services.booking import CANCELLED, NOT_FOUND, Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect

KEY = "web:alice"


@pytest.fixture
def setup(tmp_path) -> tuple[Booking, Conversations, str]:
    """A booking service and a conversation store over one database, and one pending proposal of KEY's."""
    conn = connect(tmp_path / "d.db")
    booking = Booking(Bookings(conn), now=lambda: datetime(2026, 11, 29, 10, tzinfo=UTC))
    picks = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))
    booking.remember_offers(KEY, [p.offer for p in picks])
    return booking, Conversations(conn), booking.propose_trip(KEY, flight_offer_id=picks[0].offer.id).proposal.id


def test_the_first_confirm_books_and_saves_one_message_with_the_outcome(setup):
    booking, conversations, proposal_id = setup
    decision = decide(booking, conversations, KEY, proposal_id, "confirm")
    assert decision.outcome.status == "confirmed"
    assert decision.card == booking.card(KEY, proposal_id) and decision.card["status"] == "confirmed"
    assert decision.message.text == decision.outcome.message
    assert decision.message.text.startswith(f"Your trip is booked, confirmation {decision.card['confirmation_code']}, ")
    assert conversations.history(KEY) == [decision.message]
    assert decision.message.role == "assistant" and decision.message.status == "ok"


def test_a_repeated_confirm_books_nothing_and_saves_nothing(setup):
    booking, conversations, proposal_id = setup
    first = decide(booking, conversations, KEY, proposal_id, "confirm")
    again = decide(booking, conversations, KEY, proposal_id, "confirm")
    assert again.outcome.status == "already_confirmed"
    assert again.message is None
    assert again.card == first.card
    assert conversations.history(KEY) == [first.message]


def test_cancel_saves_one_message_the_first_time_only(setup):
    booking, conversations, proposal_id = setup
    first = decide(booking, conversations, KEY, proposal_id, "cancel")
    again = decide(booking, conversations, KEY, proposal_id, "cancel")
    assert (first.outcome.status, first.message.text, first.card["status"]) == ("cancelled", CANCELLED, "cancelled")
    assert (again.outcome.status, again.message) == ("already_cancelled", None)
    assert conversations.history(KEY) == [first.message]


def test_confirming_a_cancelled_proposal_saves_nothing(setup):
    booking, conversations, proposal_id = setup
    decide(booking, conversations, KEY, proposal_id, "cancel")
    decision = decide(booking, conversations, KEY, proposal_id, "confirm")
    assert (decision.outcome.status, decision.message, decision.card["status"]) == ("not_pending", None, "cancelled")
    assert len(conversations.history(KEY)) == 1


@pytest.mark.parametrize("action", ["confirm", "cancel"])
@pytest.mark.parametrize(("key", "which"), [(KEY, "nope"), ("web:eve", None)], ids=["unknown id", "another users id"])
def test_an_unknown_or_another_users_proposal_is_not_found_and_nothing_is_saved(setup, action, key, which):
    booking, conversations, proposal_id = setup
    decision = decide(booking, conversations, key, which or proposal_id, action)
    assert (decision.outcome.status, decision.outcome.message, decision.card, decision.message) == (
        "not_found", NOT_FOUND, None, None
    )
    assert conversations.history(key) == []
    assert booking.card(KEY, proposal_id)["status"] == "pending"
