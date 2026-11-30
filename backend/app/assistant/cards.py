"""Turn a tool's result into a card the user is shown.

The data in a card is exactly what the tool returned, never the model's prose,
so a card shows the same offers whether it arrives live or later from history.
A proposal's status changes after the turn (confirmed, cancelled,
expired), so `refresh` rebuilds those cards from the database when shown again.
"""

from app.services.booking import Booking

# Which search tools produce a card of picks, and of which kind. A new search tool is one more line here.
_KINDS = {
    "search_flights": "flight_picks",
    "search_hotels": "hotel_picks",
}
_PROPOSE_TOOLS = {"propose_trip", "propose_flight_change", "propose_trip_cancellation"}


def card_for(tool_name: str, content: object) -> dict | None:
    """The card for one tool result, or None when the tool has no card or its result has nothing to show."""
    if tool_name in _PROPOSE_TOOLS:  # only a proposal that was made has a card; it was built by the booking service
        return content["proposal"] if isinstance(content, dict) and content.get("status") == "proposed" else None
    if tool_name == "get_my_trips":  # no trips, no card
        return {"kind": "trips", "trips": content} if isinstance(content, list) and content else None
    if tool_name == "get_my_expenses":
        return {"kind": "expenses", **content} if isinstance(content, dict) and content.get("expenses") else None
    kind = _KINDS.get(tool_name)
    if kind is None or not isinstance(content, list):
        return None
    return {"kind": kind, "picks": content}


def refresh(cards: list[dict], booking: Booking, user_id: str) -> list[dict]:
    """The cards, with each trip proposal as it is now. One that no longer resolves keeps its stored card."""
    return [
        (booking.card(user_id, card["proposal_id"]) or card) if card.get("kind") == "trip_proposal" else card
        for card in cards
    ]
