"""Turn a tool's result into a card the user is shown. Pure functions: no I/O.

The data in a card is exactly what the tool returned, never the model's prose,
so a card shows the same offers whether it arrives live or later from history.
"""

# Which tools produce a card, and of which kind. A new tool with a card is one more line here.
_KINDS = {
    "search_flights": "flight_picks",
    "search_hotels": "hotel_picks",
}


def card_for(tool_name: str, content: object) -> dict | None:
    """The card for one tool result, or None when the tool has no card or the result is not a list of picks."""
    kind = _KINDS.get(tool_name)
    if kind is None or not isinstance(content, list):
        return None
    return {"kind": kind, "picks": content}
