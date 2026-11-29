from datetime import date

from app.assistant.runner import CardReady
from app.chat import decide, print_event
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.db import connect

KEY = "terminal:dana"


def booking_with_two_proposals(tmp_path) -> tuple[Booking, str, str]:
    booking = Booking(Bookings(connect(tmp_path / "c.db")))
    picks = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))
    booking.remember_offers(KEY, [p.offer for p in picks])
    older, newer = (booking.propose_trip(KEY, flight_offer_id=p.offer.id).proposal.id for p in picks[:2])
    return booking, older, newer


def test_confirm_and_cancel_act_on_the_newest_pending_proposal(tmp_path):
    booking, older, newer = booking_with_two_proposals(tmp_path)
    assert decide(booking, KEY, "cancel") == "Proposal cancelled."
    assert booking.card(KEY, newer)["status"] == "cancelled"
    said = decide(booking, KEY, "confirm")
    card = booking.card(KEY, older)
    assert card["status"] == "confirmed"
    assert said.startswith(f"Booked. Confirmation {card['confirmation_code']}.")
    assert decide(booking, KEY, "confirm") == "There is no pending proposal."
    assert decide(booking, "terminal:other", "cancel") == "There is no pending proposal."


def test_a_proposal_card_is_printed_as_one_line(tmp_path, capsys):
    booking, _, newer = booking_with_two_proposals(tmp_path)
    card = booking.card(KEY, newer)
    print_event(CardReady(tool_call_id="t1", card=card))
    line = capsys.readouterr().out.strip()
    assert line.startswith("[proposal]") and "\n" not in line
    assert f"€{card['total_cents'] // 100}" in line and "policy ok" in line and "type confirm to book" in line
