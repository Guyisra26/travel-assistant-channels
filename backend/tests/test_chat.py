from datetime import UTC, date, datetime

from app.assistant.cards import card_for
from app.assistant.runner import CardReady
from app.chat import decide, print_event
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect

KEY = "terminal:dana"
NOW = datetime(2026, 11, 29, 10, tzinfo=UTC)  # fixed, so a change of a flight on 2026-12-07 is always before it departs


def booking_with_two_proposals(tmp_path) -> tuple[Booking, str, str]:
    booking = Booking(Bookings(connect(tmp_path / "c.db")), now=lambda: NOW)
    picks = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))
    booking.remember_offers(KEY, [p.offer for p in picks])
    older, newer = (booking.propose_trip(KEY, flight_offer_id=p.offer.id).proposal.id for p in picks[:2])
    return booking, older, newer


def test_confirm_and_cancel_act_on_the_newest_pending_proposal(tmp_path):
    booking, older, newer = booking_with_two_proposals(tmp_path)
    conversations = Conversations(connect(tmp_path / "c.db"))
    assert decide(booking, conversations, KEY, "cancel") == "Proposal cancelled."
    assert booking.card(KEY, newer)["status"] == "cancelled"
    said = decide(booking, conversations, KEY, "confirm")
    card = booking.card(KEY, older)
    assert card["status"] == "confirmed"
    assert said.startswith(f"Your trip is booked, confirmation {card['confirmation_code']}, ")
    assert decide(booking, conversations, KEY, "confirm") == "There is no pending proposal."
    assert decide(booking, conversations, "terminal:other", "cancel") == "There is no pending proposal."
    # Like every channel, each first success is saved once to the conversation shown later.
    assert [(m.role, m.text) for m in conversations.history(KEY)] == [("assistant", "Proposal cancelled."), ("assistant", said)]
    assert conversations.history("terminal:other") == []


def test_a_proposal_card_is_printed_as_one_line(tmp_path, capsys):
    booking, _, newer = booking_with_two_proposals(tmp_path)
    card = booking.card(KEY, newer)
    print_event(CardReady(tool_call_id="t1", card=card))
    line = capsys.readouterr().out.strip()
    assert line.startswith("[proposal]") and "\n" not in line
    assert f"€{card['total_cents'] // 100}" in line and "policy ok" in line and "type confirm to book" in line


def test_a_change_and_a_cancellation_card_say_what_confirm_does(tmp_path, capsys):
    booking, older, newer = booking_with_two_proposals(tmp_path)
    trip = booking.confirm(KEY, older).trip
    change = booking.card(KEY, booking.propose_trip_update(KEY, trip.id, outbound_offer_id=booking.card(KEY, newer)["outbound"]["id"]).proposal.id)
    cancellation = booking.card(KEY, booking.propose_trip_cancellation(KEY, trip.id).proposal.id)
    for card in (change, cancellation):
        print_event(CardReady(tool_call_id="t1", card=card))
    change_line, cancel_line = capsys.readouterr().out.strip().split("\n")
    assert "change the outbound flight" in change_line and "fare difference" in change_line
    assert change_line.endswith("type confirm to change")
    assert f"cancel trip {trip.confirmation_code}, refund €{trip.total_cents // 100}" in cancel_line
    assert cancel_line.endswith("type confirm to cancel")


def test_trips_and_expenses_cards_are_printed_as_one_line_each(tmp_path, capsys):
    booking, older, newer = booking_with_two_proposals(tmp_path)
    codes = [booking.confirm(KEY, p).trip.confirmation_code for p in (older, newer)]
    print_event(CardReady(tool_call_id="t1", card=card_for("get_my_trips", booking.trips(KEY))))
    expenses = booking.expenses(KEY)
    print_event(CardReady(tool_call_id="t2", card=card_for("get_my_expenses", expenses)))
    trips_line, expenses_line = capsys.readouterr().out.strip().split("\n")
    assert trips_line.strip().startswith("[trips]")
    assert trips_line.index(codes[1]) < trips_line.index(codes[0])  # newest first
    assert "booked" in trips_line
    assert expenses_line.strip() == f"[expenses] 2 expenses, total €{expenses['total_cents'] // 100}"


def test_an_addition_and_an_older_change_card_say_what_confirm_does(tmp_path, capsys):
    booking, older, newer = booking_with_two_proposals(tmp_path)
    trip = booking.confirm(KEY, older).trip
    hotel = next(p.offer for p in Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9)) if p.offer.total_cents < 30_000)
    booking.remember_offers(KEY, [hotel])
    addition = booking.card(KEY, booking.propose_trip_update(KEY, trip.id, hotel_offer_id=hotel.id).proposal.id)
    change = booking.card(KEY, booking.propose_trip_update(KEY, trip.id, outbound_offer_id=booking.card(KEY, newer)["outbound"]["id"]).proposal.id)
    # A card saved before an update could set several items names its one item as changed_item and previous;
    # one saved before hotels and additions, as changed_leg and previous_flight.
    [only], saved = change["changes"], {k: v for k, v in change.items() if k != "changes"}
    for card in (addition, change, saved | {"changed_item": "outbound", "previous": only["previous"]},
                 saved | {"changed_leg": "outbound", "previous_flight": only["previous"]}):
        print_event(CardReady(tool_call_id="t1", card=card))
    add_line, change_line, *saved_lines = capsys.readouterr().out.strip().split("\n")
    assert f"add the hotel, new total €{addition['total_cents'] // 100} (price difference +€{hotel.total_cents // 100})" in add_line
    assert add_line.endswith("type confirm to add")
    assert saved_lines == [change_line, change_line] and "change the outbound flight" in change_line


def test_an_update_of_several_items_is_printed_as_one_line_with_each_change(tmp_path, capsys):
    booking, older, newer = booking_with_two_proposals(tmp_path)
    trip = booking.confirm(KEY, older).trip
    hotel = next(p.offer for p in Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9)) if p.offer.total_cents < 30_000)
    booking.remember_offers(KEY, [hotel])
    ids = {"outbound_offer_id": booking.card(KEY, newer)["outbound"]["id"], "hotel_offer_id": hotel.id}
    card = booking.card(KEY, booking.propose_trip_update(KEY, trip.id, **ids).proposal.id)
    print_event(CardReady(tool_call_id="t1", card=card))
    line = capsys.readouterr().out.strip()
    assert line.startswith(f"[proposal] change the outbound flight and add the hotel, new total €{card['total_cents'] // 100} (price difference ")
    assert line.endswith("policy ok: type confirm to update") and "\n" not in line
