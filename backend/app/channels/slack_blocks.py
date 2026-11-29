"""Turn one reply and its cards into Slack Block Kit blocks. Pure functions: no I/O.

The reply text goes into a `markdown` block, which renders the standard
Markdown the model writes (**bold**, lists, links) as it is, so nothing has to
be translated into Slack's own "mrkdwn" dialect.

A card's numbers come from the card, which is the tool's own result, never the
model's prose. Values from an offer are escaped, so a hotel called "<!here>"
cannot ping anyone.

A pending trip proposal carries Confirm and Cancel buttons. A click comes back
to /slack/events with the button's action id and its value, the proposal id;
the channel then redraws the message from the stored cards, without buttons.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from app.services.booking import SIMULATED

# Slack's limit for the text of ALL markdown blocks in one message together, so
# splitting the text into several blocks would not let a longer reply through.
MARKDOWN_LIMIT = 12_000
CUT_NOTE = "\n\n… (The rest of this reply is too long for one Slack message.)"
SAMPLE_DATA_NOTE = "Sample data, not live prices."

LABELS = {
    "best_overall": "Best overall",
    "most_convenient": "Most convenient",
    "cheapest": "Cheapest",
    "alternative": "Alternative",
}
# shortcut: only the currency the offers use today has a symbol; add a line per currency when a provider sells in more.
SYMBOLS = {"EUR": "€"}
# The action ids a Confirm or Cancel click sends back.
CONFIRM_ACTION, CANCEL_ACTION = "proposal_confirm", "proposal_cancel"
TRIP_STATUS = {"booked": "Booked", "sent_for_review": "Sent for manager review"}


def blocks_for_reply(text: str, cards: list[dict]) -> list[dict]:
    """The blocks of one reply: its text first, then each card's blocks in order."""
    if len(text) > MARKDOWN_LIMIT:
        text = text[: MARKDOWN_LIMIT - len(CUT_NOTE)] + CUT_NOTE
    blocks = [{"type": "markdown", "text": text}]
    for card in cards:
        blocks += _card_blocks(card)
    return blocks


def money(cents: int, currency: str) -> str:
    """€296 for a whole amount, €296.50 otherwise; 296.50 USD for a currency without a known symbol."""
    amount = f"{cents // 100}" if cents % 100 == 0 else f"{cents // 100}.{cents % 100:02d}"
    symbol = SYMBOLS.get(currency)
    return f"{symbol}{amount}" if symbol else f"{amount} {currency}"


def _card_blocks(card: dict) -> list[dict]:
    kind = card.get("kind")
    if kind in _DESCRIBE:
        return _picks(card, _DESCRIBE[kind])
    render = _RENDER.get(kind)
    return render(card) if render else []  # a card kind this channel does not know yet is left out rather than breaking the reply


def _picks(card: dict, describe: Callable[[dict], str]) -> list[dict]:
    """One section per pick, its reason under it, and a sample-data note when any offer is not live."""
    blocks = []
    for pick in card["picks"]:
        headline = f"*{LABELS[pick['label']]}* · {describe(pick['offer'])}"
        blocks.append(_section(headline))
        blocks.append(_context(pick["reason"]))
    if any(pick["offer"]["source"] == "fallback" for pick in card["picks"]):
        blocks.append(_context(SAMPLE_DATA_NOTE))
    return blocks


def _flight(offer: dict) -> str:
    stops = "Nonstop" if offer["stops"] == 0 else f"{offer['stops']} stop{'s' if offer['stops'] > 1 else ''}"
    return (
        f"{_escape(offer['airline'])} {_escape(offer['flight_number'])}\n"
        f"{_escape(offer['origin'])} → {_escape(offer['destination'])} · "
        f"{_when(offer['depart_at'])} → {_when(offer['arrive_at'])}\n"
        f"{stops} · {offer['cabin'].capitalize()} · *{money(offer['price_cents'], offer['currency'])}*"
    )


def _hotel(offer: dict) -> str:
    return (
        f"{_escape(offer['name'])}\n"
        f"Rated {offer['rating']} · {offer['distance_to_center_km']} km from the center\n"
        f"*{money(offer['nightly_cents'], offer['currency'])}* a night · "
        f"{money(offer['total_cents'], offer['currency'])} total"
    )


# How each card kind of picks describes one offer. A new kind of picks is one function and one line here.
_DESCRIBE: dict[str, Callable[[dict], str]] = {"flight_picks": _flight, "hotel_picks": _hotel}
_PROPOSAL_ITEMS = (("Flight", "outbound", _flight), ("Return flight", "return_flight", _flight), ("Hotel", "hotel", _hotel))


def _proposal(card: dict) -> list[dict]:
    """The offers and the total, each policy note, where it stands, and while it is pending, Confirm and Cancel."""
    items = [f"*{name}* · {describe(card[field])}" for name, field, describe in _PROPOSAL_ITEMS if card[field]]
    items.append(f"Total *{money(card['total_cents'], card['currency'])}*")
    blocks = [_section("\n\n".join(items))]
    blocks += [_context(violation["message"]) for violation in card["policy"]["violations"]]
    if card["business_reason"]:
        blocks.append(_context(f"Business reason: {card['business_reason']}"))
    blocks.append({"type": "section", "text": {"type": "plain_text", "text": _status(card)}})
    blocks.append(_context(SIMULATED))
    if card["status"] == "pending":
        blocks.append(_buttons(card))
    return blocks


def _status(card: dict) -> str:
    code = card["confirmation_code"]
    if card["status"] == "pending":
        return f"Waiting for your confirmation. Expires at {datetime.fromisoformat(card['expires_at']).astimezone(UTC):%H:%M} UTC."
    return {
        "confirmed": f"Booked. Confirmation {code}.",
        "sent_for_review": f"Sent for manager review. Confirmation {code}.",
        "cancelled": "Cancelled.",
        "expired": "Expired.",
    }[card["status"]]


def _buttons(card: dict) -> dict:
    """Confirm and Cancel. Each carries the proposal id as its value; the click is checked against the clicking user."""
    proposal_id = card["proposal_id"]
    confirm = "Send for manager review" if card["policy"]["level"] == "soft" else "Confirm"
    return {
        "type": "actions",
        "block_id": f"proposal:{proposal_id}",
        "elements": [
            {"type": "button", "action_id": CONFIRM_ACTION, "style": "primary",
             "text": {"type": "plain_text", "text": confirm}, "value": proposal_id},
            {"type": "button", "action_id": CANCEL_ACTION, "text": {"type": "plain_text", "text": "Cancel"}, "value": proposal_id},
        ],
    }


# shortcut: one section holds at most 3000 characters (about 30 trips or 40 expenses); page the list when users have more.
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
        lines.append(" · ".join([f"*{trip['confirmation_code']}*", *flights, *hotel, *money_and_status]))
    return [_section("\n".join(lines))]


def _expenses(card: dict) -> list[dict]:
    """One line per expense, then the total, or a note that there is no single total."""
    lines = [f"{_escape(e['description'])} · {money(e['amount_cents'], e['currency'])}" for e in card["expenses"]]
    if card["currency"]:
        lines.append(f"*Total {money(card['total_cents'], card['currency'])}*")
    else:
        lines.append("No single total: these are in more than one currency.")
    return [_section("\n".join(lines))]


_RENDER: dict[str, Callable[[dict], list[dict]]] = {"trip_proposal": _proposal, "trips": _trips, "expenses": _expenses}


def _section(text: str) -> dict:
    """A section of Slack mrkdwn. Anything in `text` from outside must already be escaped."""
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def _context(text: str) -> dict:
    """A line of small grey text. Plain text, so nothing in it is read as markup."""
    return {"type": "context", "elements": [{"type": "plain_text", "text": text}]}


def _when(iso: str) -> str:
    """'2026-12-07T12:30:00' -> 'Mon 07 Dec 12:30' (the airport's local time, as the offer gives it)."""
    return f"{datetime.fromisoformat(iso):%a %d %b %H:%M}"


def _escape(value: str) -> str:
    """The three characters Slack's mrkdwn reads as markup (links, mentions), as Slack asks for them."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
