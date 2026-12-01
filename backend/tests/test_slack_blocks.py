import json
from datetime import UTC, date, datetime

import pytest

from app.assistant.cards import card_for
from app.channels.slack_blocks import MARKDOWN_LIMIT, blocks_for_reply, chosen, money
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


def sections(blocks: list[dict]) -> list[dict]:
    return [b for b in blocks if b["type"] == "section"]


def choose_buttons(blocks: list[dict]) -> list[dict]:
    return [b["accessory"] for b in blocks if b.get("accessory", {}).get("action_id") == "pick_choose"]


def test_a_flight_card_is_a_header_then_each_pick_after_a_divider_with_a_choose_button_and_its_reason():
    card = flight_card()
    first, second = card["picks"][0], card["picks"][1]
    assert (first["label"], first["offer"]["stops"], first["offer"]["price_cents"]) == ("best_overall", 0, 29600)
    assert (second["label"], second["offer"]["stops"]) == ("cheapest", 1)
    blocks = blocks_for_reply("Three picks.", [card])
    assert blocks[0] == {"type": "markdown", "text": "Three picks."}
    assert blocks[1] == {"type": "header", "text": {"type": "plain_text", "text": "Flights · TLV → BER · Mon 07 Dec"}}
    assert [b["type"] for b in blocks[2:]] == ["divider", "section", "context"] * len(card["picks"]) + ["context"]
    section, context = blocks[3], blocks[4]
    assert section["text"]["type"] == "mrkdwn"
    assert section["text"]["text"].split("\n")[0] == "*Best overall*"
    for shown in ["El Al LY 303", "TLV → BER", "Mon 07 Dec 12:30", "Mon 07 Dec 16:38", "Nonstop", "Economy", "€296"]:
        assert shown in section["text"]["text"]
    assert section["accessory"] == {
        "type": "button", "action_id": "pick_choose", "text": {"type": "plain_text", "text": "Choose"},
        "value": "I'll take El Al LY 303 on Mon 7 Dec, 12:30 to 16:38.",  # the web's sentence for the same pick
    }
    assert context == {"type": "context", "elements": [{"type": "plain_text", "text": first["reason"]}]}
    assert "Cheapest" in blocks[6]["text"]["text"] and "1 stop" in blocks[6]["text"]["text"]
    assert "best_overall" not in rendered(blocks[1:])
    buttons = choose_buttons(blocks)
    assert len(buttons) == len(card["picks"])
    for button, pick in zip(buttons, card["picks"]):
        assert f"{pick['offer']['airline']} {pick['offer']['flight_number']}" in button["value"]


def test_a_pick_already_on_the_users_trip_has_no_choose_button_and_says_so():
    card = flight_card()  # picks saved before they were marked have no "booked": each keeps its button
    card["picks"][0]["booked"] = True
    blocks = blocks_for_reply("x", [card])
    assert "accessory" not in blocks[3] and len(choose_buttons(blocks)) == len(card["picks"]) - 1
    assert blocks[4]["elements"][1:] == [{"type": "plain_text", "text": "On your trip."}]


def test_a_flight_with_several_stops_says_how_many():
    card = flight_card()
    card["picks"][0]["offer"]["stops"] = 2
    assert "2 stops" in sections(blocks_for_reply("x", [card]))[0]["text"]["text"]


def test_a_hotel_card_is_a_header_then_each_pick_after_a_divider_with_a_choose_button_and_its_reason():
    card = hotel_card()
    first = card["picks"][0]["offer"]
    blocks = blocks_for_reply("A hotel.", [card])
    assert blocks[1] == {"type": "header", "text": {"type": "plain_text", "text": "Hotels · Berlin · 07 Dec → 09 Dec"}}
    assert [b["type"] for b in blocks[2:]] == ["divider", "section", "context"] * len(card["picks"]) + ["context"]
    text = blocks[3]["text"]["text"]
    assert text.split("\n")[0] == "*Best overall*"
    for shown in [first["name"], f"Rated {first['rating']}", f"{first['distance_to_center_km']} km",
                  money(first["nightly_cents"], "EUR"), money(first["total_cents"], "EUR")]:
        assert shown in text
    assert blocks[4]["elements"][0]["text"] == card["picks"][0]["reason"]
    assert [b["value"] for b in choose_buttons(blocks)] == [f"I'll take {p['offer']['name']}." for p in card["picks"]]


def test_without_choosable_no_pick_has_a_button():
    blocks = blocks_for_reply("x", [flight_card(), hotel_card()], choosable=False)
    assert "pick_choose" not in rendered(blocks)
    assert not any("accessory" in b for b in blocks)
    assert len(sections(blocks)) == 6  # the picks themselves are all still shown


@pytest.mark.parametrize(
    ("level", "note"),
    [("soft", "Outside travel policy, needs a business reason. Hotel over the nightly cap."),
     ("hard", "Not allowed by travel policy. Hotel over the nightly cap.")],
)
def test_a_pick_outside_policy_shows_the_policy_message_next_to_its_reason(level, note):
    card = hotel_card()
    card["picks"][0]["policy"] = {"level": level, "rule": "hotel_nightly_cap", "message": "Hotel over the nightly cap."}
    card["picks"][1]["policy"] = {"level": "ok", "rule": None, "message": None}
    blocks = blocks_for_reply("x", [card])
    assert blocks[4]["elements"] == [{"type": "plain_text", "text": card["picks"][0]["reason"]}, {"type": "plain_text", "text": note}]
    assert blocks[7]["elements"] == [{"type": "plain_text", "text": card["picks"][1]["reason"]}]


def test_chosen_drops_every_choose_button_and_marks_the_chosen_pick_under_its_reason():
    blocks = blocks_for_reply("x", [flight_card(), hotel_card()])
    before = rendered(blocks)
    value = choose_buttons(blocks)[1]["value"]
    marked = chosen(blocks, value)
    assert rendered(blocks) == before  # the input is left as it was
    assert choose_buttons(marked) == []
    line = {"type": "context", "elements": [{"type": "mrkdwn", "text": "Chosen: Air France AF 681"}]}
    assert value == "I'll take Air France AF 681 on Mon 7 Dec, 17:45 to 00:15."
    # The second pick is blocks 5 (divider), 6 (section), 7 (reason); the mark comes right after its reason.
    assert marked[8] == line
    assert marked[:8] + marked[9:] == [{k: v for k, v in b.items() if k != "accessory"} for b in blocks]


def within_slack_limits(blocks: list[dict]) -> None:
    assert len(blocks) <= 50
    for block in blocks:
        if block["type"] == "header":
            assert len(block["text"]["text"]) <= 150
        if block["type"] == "section":
            assert len(block["text"]["text"]) <= 3000
        if block["type"] == "context":
            assert all(len(element["text"]) <= 3000 for element in block["elements"])
        if "accessory" in block:
            assert len(block["accessory"]["text"]["text"]) <= 75 and len(block["accessory"]["value"]) <= 2000


def test_long_names_and_reasons_and_many_cards_stay_within_slacks_limits():
    card = hotel_card()
    card["picks"][0]["offer"]["name"] = "Grand & " * 1000
    card["picks"][0]["offer"]["city"] = "Berlin" * 100
    card["picks"][0]["reason"] = "Because " * 1000
    card["picks"][0]["policy"] = {"level": "soft", "rule": "x", "message": "Over the cap. " * 500}
    blocks = blocks_for_reply("x", [card])
    within_slack_limits(blocks)
    within_slack_limits(chosen(blocks, choose_buttons(blocks)[0]["value"]))
    many = blocks_for_reply("x", [flight_card() for _ in range(10)])
    within_slack_limits(many)
    within_slack_limits(chosen(many, choose_buttons(many)[-1]["value"]))
    assert len(many) > 40  # as many whole cards as fit, not none


def test_sample_data_line_appears_only_for_fallback_offers():
    note = "Sample data, not live prices."
    assert rendered(blocks_for_reply("x", [flight_card()])).count(note) == 1
    assert rendered(blocks_for_reply("x", [flight_card(), hotel_card()])).count(note) == 2  # one per card
    assert note not in rendered(blocks_for_reply("x", [live(flight_card()), live(hotel_card())]))


def test_a_search_that_found_nothing_renders_nothing():
    assert blocks_for_reply("x", [{"kind": "hotel_picks", "picks": []}]) == [{"type": "markdown", "text": "x"}]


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
    blocks = blocks_for_reply("x", [card])
    assert "Bed &amp; Breakfast &lt;!channel&gt;" in sections(blocks)[0]["text"]["text"]
    [mark] = [b for b in chosen(blocks, choose_buttons(blocks)[0]["value"]) if "Chosen" in rendered([b])]
    assert mark["elements"][0]["text"] == "Chosen: Bed &amp; Breakfast &lt;!channel&gt;"  # the section's text, still escaped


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
    assert blocks[1]["type"] == "header" and blocks[1]["text"]["text"].startswith("Trip proposal · Tel Aviv to Berlin · ")
    assert [b["type"] for b in blocks[-2:]] == ["divider", "actions"]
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
    change = booking.propose_trip_update(KEY, trip.id, outbound_offer_id=new.id).proposal.id
    cancellation = booking.propose_trip_cancellation(KEY, trip.id).proposal.id
    return booking.card(KEY, change), booking.card(KEY, cancellation), booking


def test_a_flight_change_shows_the_new_flight_what_it_replaces_and_the_fare_difference():
    card, _, _ = change_and_cancellation_cards()
    blocks = blocks_for_reply("x", [card])
    assert blocks[1]["type"] == "header" and blocks[1]["text"]["text"].startswith("Flight change · Tel Aviv to Berlin · ")
    [actions] = actions_blocks(blocks)
    assert [e["text"]["text"] for e in actions["elements"]] == ["Confirm change", "Cancel"]
    shown = rendered(blocks)
    new, old = card["outbound"], card["changes"][0]["previous"]
    assert f"Change trip {card['confirmation_code']}" in shown
    assert f"{new['airline']} {new['flight_number']}" in shown and f"was: {old['airline']} {old['flight_number']}" in shown
    assert f"Fare difference *{money(card['difference_cents'], 'EUR')}*" in shown and card["difference_cents"] < 0
    assert f"New total *{money(card['total_cents'], 'EUR')}*" in shown
    assert SIMULATED_BY_KIND["flight_change"] in shown


@pytest.mark.parametrize(
    "keys", [("changed_item", "previous"), ("changed_leg", "previous_flight")], ids=["before several items", "before trip updates"]
)
def test_a_flight_change_card_saved_in_an_older_shape_renders_the_same(keys):
    card, _, _ = change_and_cancellation_cards()
    [change] = card["changes"]
    older = {k: v for k, v in card.items() if k != "changes"} | dict(zip(keys, (change["item"], change["previous"])))
    assert blocks_for_reply("x", [older]) == blocks_for_reply("x", [card])


def test_an_update_of_several_items_shows_each_new_item_what_it_replaces_and_one_difference():
    booking, flights, hotels = booking_with_offers()
    (old_out, new_out), (old_hotel, new_hotel) = (
        [o for o in offers if check(o).level == "ok"][:2] for offers, check in ((flights, check_flight), (hotels, check_hotel))
    )
    trip = booking.confirm(KEY, booking.propose_trip(KEY, flight_offer_id=old_out.id, hotel_offer_id=old_hotel.id).proposal.id).trip
    card = booking.card(KEY, booking.propose_trip_update(KEY, trip.id, outbound_offer_id=new_out.id, hotel_offer_id=new_hotel.id).proposal.id)
    blocks = blocks_for_reply("x", [card])
    assert blocks[1]["text"]["text"].startswith("Trip update · Tel Aviv to Berlin · ")
    [actions] = actions_blocks(blocks)
    assert [e["text"]["text"] for e in actions["elements"]] == ["Confirm change", "Cancel"]
    shown = rendered(blocks)
    assert f"Update trip {trip.confirmation_code}" in shown and f"trip {trip.id}" not in shown
    assert f"*New flight* · {new_out.airline} {new_out.flight_number}" in shown and f"was: {old_out.airline} {old_out.flight_number}" in shown
    assert f"*New hotel* · {new_hotel.name}" in shown and f"was: {old_hotel.name}" in shown
    difference = new_out.price_cents - old_out.price_cents + new_hotel.total_cents - old_hotel.total_cents
    assert shown.count("difference") == 1 and f"Price difference *{money(difference, 'EUR')}*" in shown
    booking.confirm(KEY, card["proposal_id"])
    assert f"Trip updated. Confirmation {trip.confirmation_code}." in rendered(blocks_for_reply("x", [booking.card(KEY, card["proposal_id"])]))


def test_an_added_return_flight_shows_no_previous_flight_and_what_it_adds():
    booking, flights, _ = booking_with_offers()
    backs = [p.offer for p in Catalog(FallbackProvider()).flights("Berlin", "Tel Aviv", date(2026, 12, 9))]
    booking.remember_offers(KEY, backs)
    out, back = (next(f for f in offers if check_flight(f).level == "ok") for offers in (flights, backs))
    trip = booking.confirm(KEY, booking.propose_trip(KEY, flight_offer_id=out.id).proposal.id).trip
    card = booking.card(KEY, booking.propose_trip_update(KEY, trip.id, return_flight_offer_id=back.id).proposal.id)
    blocks = blocks_for_reply("x", [card])
    assert blocks[1]["text"]["text"].startswith("Add return flight · Tel Aviv to Berlin · ")
    [actions] = actions_blocks(blocks)
    assert [e["text"]["text"] for e in actions["elements"]] == ["Confirm change", "Cancel"]
    shown = rendered(blocks)
    assert f"Add to trip {trip.confirmation_code}" in shown and "was:" not in shown
    assert f"*New return flight* · {back.airline} {back.flight_number}" in shown
    assert f"Price difference *+{money(back.price_cents, 'EUR')}*" in shown
    assert f"New total *{money(out.price_cents + back.price_cents, 'EUR')}*" in shown
    booking.confirm(KEY, card["proposal_id"])
    assert f"Return flight added. Confirmation {trip.confirmation_code}." in rendered(blocks_for_reply("x", [booking.card(KEY, card["proposal_id"])]))


def test_a_hotel_change_shows_the_new_hotel_and_the_one_it_replaces():
    booking, _, hotels = booking_with_offers()
    old, new = [h for h in hotels if check_hotel(h).level == "ok"][:2]
    trip = booking.confirm(KEY, booking.propose_trip(KEY, hotel_offer_id=old.id).proposal.id).trip
    card = booking.card(KEY, booking.propose_trip_update(KEY, trip.id, hotel_offer_id=new.id).proposal.id)
    blocks = blocks_for_reply("x", [card])
    assert blocks[1]["text"]["text"].startswith("Hotel change · Berlin · ")
    shown = rendered(blocks)
    assert f"Change trip {trip.confirmation_code}" in shown
    assert f"*New hotel* · {new.name}" in shown and f"was: {old.name}" in shown
    assert f"Price difference *{'+' if new.total_cents > old.total_cents else ''}{money(new.total_cents - old.total_cents, 'EUR')}*" in shown
    booking.confirm(KEY, card["proposal_id"])
    assert f"Hotel changed. Confirmation {trip.confirmation_code}." in rendered(blocks_for_reply("x", [booking.card(KEY, card["proposal_id"])]))


def test_a_cancellation_shows_the_trip_and_its_refund_and_once_confirmed_no_buttons():
    _, card, booking = change_and_cancellation_cards()
    blocks = blocks_for_reply("x", [card])
    assert blocks[1]["type"] == "header" and blocks[1]["text"]["text"].startswith("Trip cancellation · Tel Aviv to Berlin · ")
    [actions] = actions_blocks(blocks)
    assert [e["text"]["text"] for e in actions["elements"]] == ["Confirm cancellation", "Keep trip"]
    shown = rendered(blocks)
    assert f"Cancel trip {card['confirmation_code']}" in shown and f"Refund *{money(card['total_cents'], 'EUR')}*" in shown
    assert SIMULATED_BY_KIND["trip_cancellation"] in shown
    booking.confirm(KEY, card["proposal_id"])
    confirmed = blocks_for_reply("x", [booking.card(KEY, card["proposal_id"])])
    assert actions_blocks(confirmed) == [] and "divider" not in rendered(confirmed)
    assert f"Trip cancelled. Confirmation {card['confirmation_code']}." in rendered(confirmed)
    trips = blocks_for_reply("x", [card_for("get_my_trips", booking.trips(KEY))])
    assert "Cancelled" in trips[2]["text"]["text"]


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
    header, section = blocks_for_reply("Your trips.", [card])[1:]
    assert header == {"type": "header", "text": {"type": "plain_text", "text": "Your trips"}}
    lines = section["text"]["text"].split("\n")
    assert len(lines) == 2
    assert newer in lines[0] and lines[0].startswith("*Tel Aviv to Berlin* · 7–9 Dec 2026") and "Budget House Berlin" in lines[0] and "Booked" in lines[0]
    assert money(card["trips"][0]["total_cents"], "EUR") in lines[0]
    assert older in lines[1] and "TLV → BER" not in lines[1]


def test_an_expenses_card_is_one_line_per_expense_and_a_total():
    booking, _ = booked()
    card = card_for("get_my_expenses", booking.expenses(KEY))
    header, section = blocks_for_reply("Your expenses.", [card])[1:]
    assert header == {"type": "header", "text": {"type": "plain_text", "text": "Your expenses"}}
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
    text = blocks_for_reply("x", [card])[2]["text"]["text"]
    assert "€1" in text and "2 USD" in text
    assert text.endswith("No single total: these are in more than one currency.")


def test_trip_and_expense_values_cannot_inject_slack_markup():
    booking, _ = booked()
    trips, expenses = card_for("get_my_trips", booking.trips(KEY)), card_for("get_my_expenses", booking.expenses(KEY))
    trips["trips"][0]["hotel"]["name"] = "<!channel>"
    expenses["expenses"][0]["description"] = "Hotel <!here>"
    assert "<!" not in mrkdwn_texts(blocks_for_reply("x", [trips, expenses]))


def test_a_flight_shows_its_duration_and_a_card_saved_without_one_still_renders():
    from app.channels.slack_blocks import _flight

    offer = {"airline": "El Al", "flight_number": "LY 303", "origin": "TLV", "destination": "BER", "depart_at": "2026-12-07T12:30:00",
             "arrive_at": "2026-12-07T16:38:00", "stops": 0, "cabin": "economy", "price_cents": 29600, "currency": "EUR"}
    assert "Nonstop · 4h 08m · Economy" in _flight({**offer, "duration_minutes": 248})
    assert "Nonstop · Economy" in _flight(offer)


def test_two_itineraries_that_start_with_the_same_flight_get_different_choose_sentences():
    # Real results: one first flight, two connections. One sentence for both would choose both.
    card = flight_card()
    first, second = card["picks"][0], card["picks"][1]
    second["offer"] = {**first["offer"], "id": "FL-OTHER-CONNECTION", "arrive_at": "2026-12-07T22:55:00"}
    values = [b["value"] for b in choose_buttons(blocks_for_reply("x", [card]))]
    assert values[0] != values[1] and values[1].endswith("to 22:55.")
