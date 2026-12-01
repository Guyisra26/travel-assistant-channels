"""Turn one reply and its cards into Slack Block Kit blocks. Pure functions: no I/O.

The reply text goes into a `markdown` block, which renders the standard
Markdown the model writes (**bold**, lists, links) as it is, so nothing has to
be translated into Slack's own "mrkdwn" dialect.

A card's numbers come from the card, which is the tool's own result, never the
model's prose. Values from an offer are escaped, so a hotel called "<!here>"
cannot ping anyone.

Each pick of a live reply carries a Choose button. Its value is the sentence a
click sends as the user's message, the one the web's button sends; once the
conversation has moved on, a redraw shows the picks without buttons. A pick
already on the user's trip has no button, only a note.

A pending proposal (a new trip, an update of a trip or a trip's cancellation)
carries Confirm and Cancel buttons. A click comes back to /slack/events with
the button's action id and its value, the proposal id; the channel then
redraws the message from the stored cards, without buttons.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from app.services.booking import SIMULATED_BY_KIND

# Slack's limit for the text of ALL markdown blocks in one message together, so
# splitting the text into several blocks would not let a longer reply through.
MARKDOWN_LIMIT = 12_000
CUT_NOTE = "\n\n… (The rest of this reply is too long for one Slack message.)"
SAMPLE_DATA_NOTE = "Sample data, not live prices."
ON_TRIP_NOTE = "On your trip."

LABELS = {
    "best_overall": "Best overall",
    "most_convenient": "Most convenient",
    "cheapest": "Cheapest",
    "alternative": "Alternative",
}
# shortcut: only the currency the offers use today has a symbol; add a line per currency when a provider sells in more.
SYMBOLS = {"EUR": "€"}
# The action ids a Confirm, Cancel or Choose click sends back.
CONFIRM_ACTION, CANCEL_ACTION, PICK_ACTION = "proposal_confirm", "proposal_cancel", "pick_choose"
# Slack's limits: 50 blocks a message (one kept free for the "Chosen" line a click adds), 150 characters
# in a header, 3000 in a text, 2000 in a button's value. Past one, Slack refuses the whole message.
MAX_BLOCKS, HEADER_LIMIT, TEXT_LIMIT, VALUE_LIMIT = 49, 150, 3000, 2000
TRIP_STATUS = {"booked": "Booked", "sent_for_review": "Sent for manager review", "cancelled": "Cancelled"}
# Per kind of proposal: what a confirmed one did, and the label of its Confirm button.
# A trip update (kind "flight_change") takes its title and its done words from UPDATE, or from SEVERAL when it sets more than one item.
DONE = {"trip": "Booked", "trip_cancellation": "Trip cancelled"}
CONFIRM_LABEL = {"trip": "Confirm", "flight_change": "Confirm change", "trip_cancellation": "Confirm cancellation"}
TITLE = {"trip": "Trip proposal", "trip_cancellation": "Trip cancellation"}
# A trip update, by the item it sets and whether it replaces one: its title, and what a confirmed one did.
UPDATE = {
    ("outbound", True): ("Flight change", "Flight changed"),
    ("return", True): ("Flight change", "Flight changed"),
    ("hotel", True): ("Hotel change", "Hotel changed"),
    ("outbound", False): ("Add outbound flight", "Outbound flight added"),
    ("return", False): ("Add return flight", "Return flight added"),
    ("hotel", False): ("Add hotel", "Hotel added"),
}
SEVERAL = ("Trip update", "Trip updated")
# The words the web shows before a pick's policy message.
POLICY_NOTE = {"soft": "Outside travel policy, needs a business reason.", "hard": "Not allowed by travel policy."}


def blocks_for_reply(text: str, cards: list[dict], choosable: bool = True) -> list[dict]:
    """The blocks of one reply: its text first, then each card's blocks in order. Only when `choosable` do picks have a Choose button."""
    if len(text) > MARKDOWN_LIMIT:
        text = text[: MARKDOWN_LIMIT - len(CUT_NOTE)] + CUT_NOTE
    blocks = [{"type": "markdown", "text": text}]
    for card in cards:
        more = _card_blocks(card, choosable)
        if len(blocks) + len(more) <= MAX_BLOCKS:  # a card that does not fit is left out whole, so Slack still takes the rest
            blocks += more
    return blocks


def chosen(blocks: list[dict], value: str) -> list[dict]:
    """A message's blocks after a click on the Choose button with `value`: no Choose button left, and "Chosen: …" under that pick."""
    at = next(i for i, block in enumerate(blocks) if _choose(block) and block["accessory"]["value"] == value)
    line = blocks[at]["text"]["text"].split("\n")[1]  # the offer's first line, under the label; already escaped
    mark = {"type": "context", "elements": [{"type": "mrkdwn", "text": f"Chosen: {line}"[:TEXT_LIMIT]}]}
    unbuttoned = [{k: v for k, v in block.items() if k != "accessory"} if _choose(block) else block for block in blocks]
    return [*unbuttoned[: at + 2], mark, *unbuttoned[at + 2 :]]  # after the pick's section and its reason


def _choose(block: dict) -> bool:
    return block.get("accessory", {}).get("action_id") == PICK_ACTION


def money(cents: int, currency: str) -> str:
    """€296 for a whole amount, €296.50 otherwise; 296.50 USD for a currency without a known symbol; -€40 for a refund."""
    if cents < 0:
        return f"-{money(-cents, currency)}"
    amount = f"{cents // 100}" if cents % 100 == 0 else f"{cents // 100}.{cents % 100:02d}"
    symbol = SYMBOLS.get(currency)
    return f"{symbol}{amount}" if symbol else f"{amount} {currency}"


def _card_blocks(card: dict, choosable: bool) -> list[dict]:
    kind = card.get("kind")
    if kind in _PICKS:
        return _picks(card, choosable)
    render = _RENDER.get(kind)
    return render(card) if render else []  # a card kind this channel does not know yet is left out rather than breaking the reply


def _picks(card: dict, choosable: bool) -> list[dict]:
    """A title, then per pick a divider, the offer (with its Choose button) and its reason; a sample-data note when any offer is not live."""
    if not card["picks"]:  # a search that found nothing
        return []
    describe, title, choice = _PICKS[card["kind"]]
    blocks = [_header(title(card["picks"][0]["offer"]))]
    for pick in card["picks"]:
        section = _section(f"*{LABELS[pick['label']]}*\n{describe(pick['offer'])}")
        on_trip = [ON_TRIP_NOTE] if pick.get("booked") else []  # absent from cards saved before picks were marked
        if choosable and not on_trip:
            section["accessory"] = {"type": "button", "action_id": PICK_ACTION, "text": {"type": "plain_text", "text": "Choose"},
                                    "value": choice(pick["offer"])[:VALUE_LIMIT]}
        policy = pick.get("policy")  # absent from cards saved before picks carried their policy
        notes = [f"{POLICY_NOTE[policy['level']]} {policy['message']}"] if policy and policy["level"] != "ok" else []
        blocks += [{"type": "divider"}, section, _context(pick["reason"], *on_trip, *notes)]
    if any(pick["offer"]["source"] == "fallback" for pick in card["picks"]):
        blocks.append(_context(SAMPLE_DATA_NOTE))
    return blocks


def _flight(offer: dict) -> str:
    stops = "Nonstop" if offer["stops"] == 0 else f"{offer['stops']} stop{'s' if offer['stops'] > 1 else ''}"
    return (
        f"{_escape(offer['airline'])} {_escape(offer['flight_number'])}\n"
        f"{_escape(offer['origin'])} → {_escape(offer['destination'])} · "
        f"{_when(offer['depart_at'])} → {_when(offer['arrive_at'])}\n"
        f"{stops}{_duration(offer)} · {offer['cabin'].capitalize()} · *{money(offer['price_cents'], offer['currency'])}*"
    )


def _duration(offer: dict) -> str:
    """' · 4h 08m', or nothing for a card saved before offers carried their duration."""
    minutes = offer.get("duration_minutes")
    return f" · {minutes // 60}h {minutes % 60:02d}m" if minutes else ""


def _hotel(offer: dict) -> str:
    return (
        f"{_escape(offer['name'])}\n"
        f"Rated {offer['rating']} · {offer['distance_to_center_km']} km from the center\n"
        f"*{money(offer['nightly_cents'], offer['currency'])}* a night · "
        f"{money(offer['total_cents'], offer['currency'])} total"
    )


def _flight_title(offer: dict) -> str:
    return f"Flights · {offer['origin']} → {offer['destination']} · {datetime.fromisoformat(offer['depart_at']):%a %d %b}"


def _hotel_title(offer: dict) -> str:
    check_in, check_out = datetime.fromisoformat(offer["check_in"]), datetime.fromisoformat(offer["check_out"])
    return f"Hotels · {offer['city']} · {check_in:%d %b} → {check_out:%d %b}"


def _flight_choice(offer: dict) -> str:
    day, lands = datetime.fromisoformat(offer["depart_at"]), datetime.fromisoformat(offer["arrive_at"])
    # With both times: two itineraries can start with the same flight and differ only in the connection.
    return f"I'll take {offer['airline']} {offer['flight_number']} on {day:%a} {day.day} {day:%b}, {day:%H:%M} to {lands:%H:%M}."


def _hotel_choice(offer: dict) -> str:
    return f"I'll take {offer['name']}."


# Per kind of picks: how one offer reads, the card's title from its first offer, and the sentence its Choose
# button sends as the user's message (the web's sends the same). A new kind of picks is three functions and one line here.
_PICKS: dict[str, tuple[Callable[[dict], str], Callable[[dict], str], Callable[[dict], str]]] = {
    "flight_picks": (_flight, _flight_title, _flight_choice),
    "hotel_picks": (_hotel, _hotel_title, _hotel_choice),
}
_PROPOSAL_ITEMS = {
    "outbound": ("Flight", "outbound", _flight), "return": ("Return flight", "return_flight", _flight), "hotel": ("Hotel", "hotel", _hotel),
}


def changes(card: dict) -> list[tuple[str, dict | None]]:
    """A trip update's changes: each item it sets ("outbound", "return" or "hotel") and the offer it replaces (None: it adds the item).

    A card saved before an update could set several items names its one item as changed_item and previous; one
    saved before hotels could be changed or items added, as changed_leg and previous_flight.
    """
    if "changes" in card:
        return [(change["item"], change["previous"]) for change in card["changes"]]
    if "changed_item" in card:
        return [(card["changed_item"], card["previous"])]
    return [(card["changed_leg"], card["previous_flight"])]


def _title_and_done(card: dict) -> tuple[str, str]:
    kind = card.get("proposal_kind", "trip")
    if kind != "flight_change":
        return TITLE[kind], DONE[kind]
    [(item, previous), *more] = changes(card)
    return SEVERAL if more else UPDATE[item, previous is not None]


def _new_item(card: dict, item: str, previous: dict | None) -> str:
    """One item a trip update sets and, under it, the offer it replaces."""
    name, field, describe = _PROPOSAL_ITEMS[item]
    return f"*New {name.lower()}* · {describe(card[field])}" + (f"\nwas: {describe(previous)}" if previous else "")


def _proposal(card: dict) -> list[dict]:
    """What it does and its money, each policy note, where it stands, and while it is pending, Confirm and Cancel."""
    kind, currency, code = card.get("proposal_kind", "trip"), card["currency"], card["confirmation_code"]
    items = [f"*{name}* · {describe(card[field])}" for name, field, describe in _PROPOSAL_ITEMS.values() if card[field]]
    if kind == "flight_change":
        changed, difference = changes(card), card["difference_cents"]
        [(item, previous), *more] = changed
        fare = not more and previous and item != "hotel"  # one flight replaced: a fare; anything else: a price
        items = [
            f"*{'Update' if more else 'Change' if previous else 'Add to'} trip {code}*",
            *(_new_item(card, *change) for change in changed),
            f"{'Fare' if fare else 'Price'} difference *{'+' if difference > 0 else ''}{money(difference, currency)}* · "
            f"New total *{money(card['total_cents'], currency)}*",
        ]
    elif kind == "trip_cancellation":
        items = [f"*Cancel trip {code}*", *items, f"Refund *{money(-card['difference_cents'], currency)}*"]
    else:
        items.append(f"Total *{money(card['total_cents'], currency)}*")
    # Where and when, from the card; a card saved before it carried them shows the kind alone.
    where = " · ".join(part for part in (_title_and_done(card)[0], card.get("title"), card.get("dates")) if part)
    blocks = [_header(where), _section("\n\n".join(items))]
    blocks += [_context(violation["message"]) for violation in card["policy"]["violations"]]
    if card["business_reason"]:
        blocks.append(_context(f"Business reason: {card['business_reason']}"))
    blocks.append({"type": "section", "text": {"type": "plain_text", "text": _status(card)}})
    blocks.append(_context(SIMULATED_BY_KIND[kind]))
    if card["status"] == "pending":
        blocks += [{"type": "divider"}, _buttons(card)]
    return blocks


def _status(card: dict) -> str:
    code = card["confirmation_code"]
    if card["status"] == "pending":
        return f"Waiting for your confirmation. Expires at {datetime.fromisoformat(card['expires_at']).astimezone(UTC):%H:%M} UTC."
    return {
        "confirmed": f"{_title_and_done(card)[1]}. Confirmation {code}.",
        "sent_for_review": f"Sent for manager review. Confirmation {code}.",
        "cancelled": "Cancelled.",
        "expired": "Expired.",
    }[card["status"]]


def _buttons(card: dict) -> dict:
    """Confirm and Cancel. Each carries the proposal id as its value; the click is checked against the clicking user."""
    proposal_id, kind = card["proposal_id"], card.get("proposal_kind", "trip")
    confirm = "Send for manager review" if card["policy"]["level"] == "soft" else CONFIRM_LABEL[kind]
    # Next to "Confirm cancellation", a plain "Cancel" would read as cancelling the trip.
    dismiss = "Keep trip" if kind == "trip_cancellation" else "Cancel"
    return {
        "type": "actions",
        "block_id": f"proposal:{proposal_id}",
        "elements": [
            {"type": "button", "action_id": CONFIRM_ACTION, "style": "primary",
             "text": {"type": "plain_text", "text": confirm}, "value": proposal_id},
            {"type": "button", "action_id": CANCEL_ACTION, "text": {"type": "plain_text", "text": dismiss}, "value": proposal_id},
        ],
    }


# shortcut: one section holds at most 3000 characters (about 30 trips or 40 expenses) and is cut past that; page the list when users have more.
def _trips(card: dict) -> list[dict]:
    """One line per trip: confirmation code, what it books, total and status."""
    lines = []
    for trip in card["trips"]:
        flights = [
            f"{_escape(f['origin'])} → {_escape(f['destination'])} {datetime.fromisoformat(f['depart_at']):%a %d %b}"
            for f in (trip["outbound"], trip["return_flight"]) if f
        ]
        hotel = [_escape(trip["hotel"]["name"])] if trip["hotel"] else []
        money_and_status = [money(trip["total_cents"], trip["currency"]), TRIP_STATUS[trip["status"]]]
        # A trip leads with where and when; one saved before it carried them leads with its flights.
        what = [f"*{_escape(trip['title'])}*", trip["dates"]] if trip.get("title") else flights
        lines.append(" · ".join([*what, f"`{trip['confirmation_code']}`", *hotel, *money_and_status]))
    return [_header("Your trips"), _section("\n".join(lines))]


def _expenses(card: dict) -> list[dict]:
    """One line per expense, then the total, or a note that there is no single total."""
    lines = [f"{_escape(e['description'])} · {money(e['amount_cents'], e['currency'])}" for e in card["expenses"]]
    if card["currency"]:
        lines.append(f"*Total {money(card['total_cents'], card['currency'])}*")
    else:
        lines.append("No single total: these are in more than one currency.")
    return [_header("Your expenses"), _section("\n".join(lines))]


_RENDER: dict[str, Callable[[dict], list[dict]]] = {"trip_proposal": _proposal, "trips": _trips, "expenses": _expenses}


def _header(text: str) -> dict:
    """A card's title in large bold. Plain text, so nothing in it is read as markup."""
    return {"type": "header", "text": {"type": "plain_text", "text": text[:HEADER_LIMIT]}}


def _section(text: str) -> dict:
    """A section of Slack mrkdwn. Anything in `text` from outside must already be escaped."""
    return {"type": "section", "text": {"type": "mrkdwn", "text": text[:TEXT_LIMIT]}}


def _context(*texts: str) -> dict:
    """A line of small grey text, one element per text. Plain text, so nothing in it is read as markup."""
    return {"type": "context", "elements": [{"type": "plain_text", "text": text[:TEXT_LIMIT]} for text in texts]}


def _when(iso: str) -> str:
    """'2026-12-07T12:30:00' -> 'Mon 07 Dec 12:30' (the airport's local time, as the offer gives it)."""
    return f"{datetime.fromisoformat(iso):%a %d %b %H:%M}"


def _escape(value: str) -> str:
    """The three characters Slack's mrkdwn reads as markup (links, mentions), as Slack asks for them."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
