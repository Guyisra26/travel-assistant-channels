"""Turn one reply and its cards into Slack Block Kit blocks. Pure functions: no I/O.

The reply text goes into a `markdown` block, which renders the standard
Markdown the model writes (**bold**, lists, links) as it is, so nothing has to
be translated into Slack's own "mrkdwn" dialect.

A card's numbers come from the card, which is the tool's own result, never the
model's prose. Values from an offer are escaped, so a hotel called "<!here>"
cannot ping anyone.
"""

from collections.abc import Callable
from datetime import datetime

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
    """One section per pick, its reason under it, and a sample-data note when any offer is not live."""
    describe = _DESCRIBE.get(card.get("kind"))
    if describe is None:
        return []  # a card kind this channel does not know yet is left out rather than breaking the reply
    blocks = []
    for pick in card["picks"]:
        headline = f"*{LABELS[pick['label']]}* · {describe(pick['offer'])}"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": headline}})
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


# How each card kind describes one offer. A new card kind is one function and one line here.
_DESCRIBE: dict[str, Callable[[dict], str]] = {"flight_picks": _flight, "hotel_picks": _hotel}


def _context(text: str) -> dict:
    """A line of small grey text. Plain text, so nothing in it is read as markup."""
    return {"type": "context", "elements": [{"type": "plain_text", "text": text}]}


def _when(iso: str) -> str:
    """'2026-12-07T12:30:00' -> 'Mon 07 Dec 12:30' (the airport's local time, as the offer gives it)."""
    return f"{datetime.fromisoformat(iso):%a %d %b %H:%M}"


def _escape(value: str) -> str:
    """The three characters Slack's mrkdwn reads as markup (links, mentions), as Slack asks for them."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
