import json
from datetime import UTC, date, datetime

import pytest

from app.assistant.cards import card_for
from app.channels.slack_blocks import MARKDOWN_LIMIT, blocks_for_reply, money
from app.domain.policy import check_flight, check_hotel
from app.services.booking import SIMULATED, SIMULATED_BY_KIND, Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.db import connect


def flight_card() -> dict:
    """A flight card exactly as the runner builds it from search_flights."""
    picks = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))
    return {"kind": "flight_picks", "picks": [p.model_dump(mode="json") for p in picks]}


def hotel_card() -> dict:
    picks = Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))
    return {"kind": "hotel_picks", "picks": [p.model_dump(mode="json") for p in picks]}


def live(card: dict) -> dict:
    """The same card as if every offer came from a live provider."""
    return {**card, "picks": [{**p, "offer": {**p["offer"], "source": "live"}} for p in card["picks"]]}


def rendered(blocks: list[dict]) -> str:
    return json.dumps(blocks, ensure_ascii=False)


def test_text_only_is_one_markdown_block():
    assert blocks_for_reply("**Three** picks:\n- one", []) == [{"type": "markdown", "text": "**Three** picks:\n- one"}]


def test_a_flight_card_shows_each_pick_then_its_reason():
    card = flight_card()
    first, second = card["picks"][0], card["picks"][1]
    assert (first["label"], first["offer"]["stops"], first["offer"]["price_cents"]) == ("best_overall", 0, 29600)
    assert (second["label"], second["offer"]["stops"]) == ("cheapest", 1)
    blocks = blocks_for_reply("Three picks.", [card])
    assert blocks[0] == {"type": "markdown", "text": "Three picks."}
    section, context = blocks[1], blocks[2]
    assert section["type"] == "section" and section["text"]["type"] == "mrkdwn"
    for shown in ["Best overall", "El Al LY 303", "TLV → BER", "Mon 07 Dec 12:30", "Mon 07 Dec 16:38", "Nonstop", "Economy", "€296"]:
        assert shown in section["text"]["text"]
    assert context == {"type": "context", "elements": [{"type": "plain_text", "text": first["reason"]}]}
    assert "Cheapest" in blocks[3]["text"]["text"]
    assert "1 stop" in blocks[3]["text"]["text"]
    assert "best_overall" not in rendered(blocks[1:])
    assert sum(b["type"] == "section" for b in blocks) == len(card["picks"])


def test_a_flight_with_several_stops_says_how_many():
    card = flight_card()
    card["picks"][0]["offer"]["stops"] = 2
    assert "2 stops" in blocks_for_reply("x", [card])[1]["text"]["text"]


def test_a_hotel_card_shows_each_pick_then_its_reason():
    card = hotel_card()
    first = card["picks"][0]["offer"]
    blocks = blocks_for_reply("A hotel.", [card])
    text = blocks[1]["text"]["text"]
    for shown in ["Best overall", first["name"], f"Rated {first['rating']}", f"{first['distance_to_center_km']} km",
                  money(first["nightly_cents"], "EUR"), money(first["total_cents"], "EUR")]:
        assert shown in text
    assert blocks[2]["elements"][0]["text"] == card["picks"][0]["reason"]


def test_sample_data_line_appears_only_for_fallback_offers():
    note = "Sample data, not live prices."
    assert rendered(blocks_for_reply("x", [flight_card()])).count(note) == 1
    assert rendered(blocks_for_reply("x", [flight_card(), hotel_card()])).count(note) == 2  # one per card
    assert note not in rendered(blocks_for_reply("x", [live(flight_card()), live(hotel_card())]))


def test_an_unknown_card_kind_renders_nothing():
    assert blocks_for_reply("x", [{"kind": "something_new", "picks": []}]) == [{"type": "markdown", "text": "x"}]


def test_long_text_is_cut_to_slacks_markdown_limit():
    blocks = blocks_for_reply("a" * (MARKDOWN_LIMIT + 500), [])
    assert len(blocks) == 1
    assert len(blocks[0]["text"]) <= MARKDOWN_LIMIT
    assert blocks[0]["text"].startswith("a" * 1000)
    assert "too long" in blocks[0]["text"]  # the reader is told it was cut
    exactly = "b" * MARKDOWN_LIMIT
    assert blocks_for_reply(exactly, []) == [{"type": "markdown", "text": exactly}]


@pytest.mark.parametrize(
    ("cents", "currency", "shown"),
    [(29600, "EUR", "€296"), (29650, "EUR", "€296.50"), (29605, "EUR", "€296.05"), (0, "EUR", "€0"),
     (29650, "USD", "296.50 USD"), (29600, "USD", "296 USD"), (-4000, "EUR", "-€40"), (-4050, "EUR", "-€40.50"),
     (-4050, "USD", "-40.50 USD")],
)
def test_money(cents, currency, shown):
    assert money(cents, currency) == shown


def test_names_from_a_provider_cannot_inject_slack_markup():
    card = hotel_card()
    card["picks"][0]["offer"]["name"] = "Bed & Breakfast <!channel>"
    text = blocks_for_reply("x", [card])[1]["text"]["text"]
    assert "Bed &amp; Breakfast &lt;!channel&gt;" in text


# Trip proposals

KEY = "slack:T1:U1"
START = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
REASON = "The client's office is next door"


def booking_with_offers() -> tuple[Booking, list, list]:
    booking = Booking(Bookings(connect(":memory:")), now=lambda: START)
    flights = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))
    hotels = Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))
    booking.remember_offers(KEY, [p.offer for p in flights + hotels])
    return booking, [p.offer for p in flights], [p.offer for p in hotels]


def proposal_card(soft: bool = False, **changes) -> dict:
    """A trip proposal card exactly as the booking service builds it (a flight and a hotel), with `changes` applied."""
    booking, flights, hotels = booking_with_offers()
    flight = next(f for f in flights if check_flight(f).level == "ok")
    hotel = next(h for h in hotels if check_hotel(h).level == ("soft" if soft else "ok"))
    outcome = booking.propose_trip(KEY, flight_offer_id=flight.id, hotel_offer_id=hotel.id, business_reason=REASON if soft else None)
    return {**booking.card(KEY, outcome.proposal.id), **changes}


def actions_blocks(blocks: list[dict]) -> list[dict]:
    return [b for b in blocks if b["type"] == "actions"]


def mrkdwn_texts(blocks: list[dict]) -> str:
    """Every text Slack reads as markup (mrkdwn), where a "<!here>" would ping."""
    return " ".join(b["text"]["text"] for b in blocks if isinstance(b.get("text"), dict) and b["text"]["type"] == "mrkdwn")


def test_a_pending_proposal_shows_its_items_total_status_and_two_buttons():
    card = proposal_card()
    blocks = blocks_for_reply("Here is the trip.", [card])
    [actions] = actions_blocks(blocks)
    pid = card["proposal_id"]
    assert actions["block_id"] == f"proposal:{pid}"
    assert actions["elements"] == [
        {"type": "button", "action_id": "proposal_confirm", "style": "primary",
         "text": {"type": "plain_text", "text": "Confirm"}, "value": pid},
        {"type": "button", "action_id": "proposal_cancel", "text": {"type": "plain_text", "text": "Cancel"}, "value": pid},
    ]
    shown = rendered(blocks)
    outbound, hotel = card["outbound"], card["hotel"]
    for text in [f"{outbound['airline']} {outbound['flight_number']}", "TLV → BER", hotel["name"],
                 money(card["total_cents"], "EUR"), "Waiting for your confirmation. Expires at 10:30 UTC.", SIMULATED]:
        assert text in shown
    assert pid not in rendered([b for b in blocks if b["type"] != "actions"])  # the id is never shown, only carried


def test_a_soft_violation_asks_to_send_for_review_and_shows_the_violation_and_the_reason():
    card = proposal_card(soft=True)
    assert card["policy"]["level"] == "soft"
    blocks = blocks_for_reply("x", [card])
    [actions] = actions_blocks(blocks)
    assert [e["text"]["text"] for e in actions["elements"]] == ["Send for manager review", "Cancel"]
    shown = rendered(blocks)
    assert card["policy"]["violations"][0]["message"] in shown
    assert REASON in shown


@pytest.mark.parametrize(
    ("status", "line"),
    [("confirmed", "Booked. Confirmation ABC123."), ("sent_for_review", "Sent for manager review. Confirmation ABC123."),
     ("cancelled", "Cancelled."), ("expired", "Expired.")],
)
def test_a_decided_proposal_has_no_buttons_and_says_what_happened(status, line):
    code = "ABC123" if status in {"confirmed", "sent_for_review"} else None
    blocks = blocks_for_reply("x", [proposal_card(status=status, confirmation_code=code)])
    assert actions_blocks(blocks) == []
    assert line in rendered(blocks)
    assert "Waiting for your confirmation" not in rendered(blocks)


def change_and_cancellation_cards() -> tuple[dict, dict, Booking]:
    """For one booked trip (two flights' worth: the outbound only), a change of its flight and a cancellation, as built by the service."""
    booking, flights, _ = booking_with_offers()
    old, new = flights[0], flights[1]
    trip = booking.confirm(KEY, booking.propose_trip(KEY, flight_offer_id=old.id).proposal.id).trip
    change = booking.propose_flight_change(KEY, trip.id, "outbound", new.id).proposal.id
    cancellation = booking.propose_trip_cancellation(KEY, trip.id).proposal.id
    return booking.card(KEY, change), booking.card(KEY, cancellation), booking


def test_a_flight_change_shows_the_new_flight_what_it_replaces_and_the_fare_difference():
    card, _, _ = change_and_cancellation_cards()
    blocks = blocks_for_reply("x", [card])
    [actions] = actions_blocks(blocks)
    assert [e["text"]["text"] for e in actions["elements"]] == ["Confirm change", "Cancel"]
    shown = rendered(blocks)
    new, old = card["outbound"], card["previous_flight"]
    assert f"Change trip {card['confirmation_code']}" in shown
    assert f"{new['airline']} {new['flight_number']}" in shown and f"was: {old['airline']} {old['flight_number']}" in shown
    assert f"Fare difference *{money(card['difference_cents'], 'EUR')}*" in shown and card["difference_cents"] < 0
    assert f"New total *{money(card['total_cents'], 'EUR')}*" in shown
    assert SIMULATED_BY_KIND["flight_change"] in shown


def test_a_cancellation_shows_the_trip_and_its_refund_and_once_confirmed_no_buttons():
    _, card, booking = change_and_cancellation_cards()
    blocks = blocks_for_reply("x", [card])
    [actions] = actions_blocks(blocks)
    assert [e["text"]["text"] for e in actions["elements"]] == ["Confirm cancellation", "Keep trip"]
    shown = rendered(blocks)
    assert f"Cancel trip {card['confirmation_code']}" in shown and f"Refund *{money(card['total_cents'], 'EUR')}*" in shown
    assert SIMULATED_BY_KIND["trip_cancellation"] in shown
    booking.confirm(KEY, card["proposal_id"])
    confirmed = blocks_for_reply("x", [booking.card(KEY, card["proposal_id"])])
    assert actions_blocks(confirmed) == []
    assert f"Trip cancelled. Confirmation {card['confirmation_code']}." in rendered(confirmed)
    trips = blocks_for_reply("x", [card_for("get_my_trips", booking.trips(KEY))])
    assert "Cancelled" in trips[1]["text"]["text"]


def test_proposal_values_cannot_inject_slack_markup():
    card = proposal_card(soft=True)
    card["hotel"]["name"] = "Bed & Breakfast <!channel>"
    card["business_reason"] = "<!here> please"
    blocks = blocks_for_reply("x", [card])
    assert "Bed &amp; Breakfast &lt;!channel&gt;" in mrkdwn_texts(blocks)
    assert "<!" not in mrkdwn_texts(blocks)


# Trips and expenses


def booked() -> tuple[Booking, list[str]]:
    """Two trips of KEY's: a hotel, then a flight and a hotel. Returns the service and the confirmation codes, oldest first."""
    booking, flights, hotels = booking_with_offers()
    hotel = next(h for h in hotels if check_hotel(h).level == "ok")
    codes = [
        booking.confirm(KEY, booking.propose_trip(KEY, **ids).proposal.id).trip.confirmation_code
        for ids in ({"hotel_offer_id": hotel.id}, {"flight_offer_id": flights[0].id, "hotel_offer_id": hotel.id})
    ]
    return booking, codes


def test_a_trips_card_is_one_line_per_trip_newest_first():
    booking, (older, newer) = booked()
    card = card_for("get_my_trips", booking.trips(KEY))
    blocks = blocks_for_reply("Your trips.", [card])[1:]
    [section] = blocks
    lines = section["text"]["text"].split("\n")
    assert len(lines) == 2
    assert newer in lines[0] and "TLV → BER" in lines[0] and "Budget House Berlin" in lines[0] and "Booked" in lines[0]
    assert money(card["trips"][0]["total_cents"], "EUR") in lines[0]
    assert older in lines[1] and "TLV → BER" not in lines[1]


def test_an_expenses_card_is_one_line_per_expense_and_a_total():
    booking, _ = booked()
    card = card_for("get_my_expenses", booking.expenses(KEY))
    [section] = blocks_for_reply("Your expenses.", [card])[1:]
    *lines, total = section["text"]["text"].split("\n")
    assert len(lines) == 3
    for line, expense in zip(lines, card["expenses"]):
        assert expense["description"] in line and money(expense["amount_cents"], "EUR") in line
    assert total == f"*Total {money(card['total_cents'], 'EUR')}*"


def test_expenses_in_several_currencies_say_there_is_no_single_total():
    card = {"kind": "expenses", "total_cents": 0, "currency": None, "expenses": [
        {"id": 1, "trip_id": 1, "description": "Hotel A", "amount_cents": 100, "currency": "EUR", "created_at": "x"},
        {"id": 2, "trip_id": 2, "description": "Hotel B", "amount_cents": 200, "currency": "USD", "created_at": "x"},
    ]}
    text = blocks_for_reply("x", [card])[1]["text"]["text"]
    assert "€1" in text and "2 USD" in text
    assert text.endswith("No single total: these are in more than one currency.")


def test_trip_and_expense_values_cannot_inject_slack_markup():
    booking, _ = booked()
    trips, expenses = card_for("get_my_trips", booking.trips(KEY)), card_for("get_my_expenses", booking.expenses(KEY))
    trips["trips"][0]["hotel"]["name"] = "<!channel>"
    expenses["expenses"][0]["description"] = "Hotel <!here>"
    assert "<!" not in mrkdwn_texts(blocks_for_reply("x", [trips, expenses]))
