"""The words for trips and proposals: titles, dates, expense lines, and the sentences the user and the model read.

Every channel picks a proposal card's words by its variant, which is decided here once.
"""

from datetime import date

from app.domain.models import FlightOffer, HotelOffer, Proposal, Trip, TripChange, TripPlan
from app.domain.policy import euros
from app.services.trip_rules import FIELD, ITEM, city

SIMULATED = "It's a simulated booking, so nothing was purchased."
# What each kind of proposal did not really do: said with its outcome and on its card.
SIMULATED_BY_KIND = {
    "trip": SIMULATED,
    "flight_change": "It's a simulated change, so nothing was charged.",
    "trip_cancellation": "It's a simulated cancellation, so no money moves.",
}
_NOUN = {
    "trip": "proposal", "trip_cancellation": "cancellation", "flight_change": "flight change", "hotel_change": "hotel change",
    "add_outbound": "addition", "add_return": "addition", "add_hotel": "addition", "trip_update": "trip update",
}


def price(offer: FlightOffer | HotelOffer) -> int:
    return offer.price_cents if isinstance(offer, FlightOffer) else offer.total_cents


def items(plan: TripPlan) -> list[tuple[str, int]]:
    """Each booked item as an expense: (description, amount in cents)."""
    items = [
        (f"Flight {f.origin}-{f.destination}, {f.airline} {f.flight_number}", f.price_cents)
        for f in (plan.outbound, plan.return_flight) if f
    ]
    if hotel := plan.hotel:
        nights = (hotel.check_out - hotel.check_in).days
        items.append((f"Hotel {hotel.name}, {nights} night{'' if nights == 1 else 's'}", hotel.total_cents))
    return items


def describe(plan: TripPlan) -> str:
    parts = [
        f"{label} {f.origin}-{f.destination} {f.depart_at:%Y-%m-%d %H:%M} ({f.airline} {f.flight_number})"
        for label, f in (("flight", plan.outbound), ("return flight", plan.return_flight)) if f
    ]
    if hotel := plan.hotel:
        parts.append(f"hotel {hotel.name} {hotel.check_in} to {hotel.check_out}")
    return "; ".join(parts)


def trip_title(plan: TripPlan) -> str:
    """"Tel Aviv to Berlin" from the first flight; with no flight, the hotel's city."""
    if flight := plan.outbound or plan.return_flight:
        return f"{city(flight.origin)} to {city(flight.destination)}"
    return plan.hotel.city


def trip_dates(plan: TripPlan) -> str:
    """From the first departure to the return's departure, else the hotel's check-out: "8–11 Dec 2026"."""
    flight = plan.outbound or plan.return_flight
    start = flight.depart_at.date() if flight else plan.hotel.check_in
    if plan.return_flight:
        end = plan.return_flight.depart_at.date()
    else:
        end = plan.hotel.check_out if plan.hotel else start
    return _date_range(start, end)


def _date_range(start: date, end: date) -> str:
    if start == end:
        return f"{start.day} {start:%b %Y}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}–{end.day} {end:%b %Y}"
    if start.year == end.year:
        return f"{start.day} {start:%b} – {end.day} {end:%b %Y}"
    return f"{start.day} {start:%b %Y} – {end.day} {end:%b %Y}"


def change_difference(plan: TripPlan, change: TripChange) -> int:
    """What one change of a trip update adds to its cost: the new item's price, minus the one it replaces."""
    return price(getattr(plan, FIELD[change.item])) - (price(change.previous) if change.previous else 0)


def difference(proposal: Proposal) -> int | None:
    """What confirming adds to the trip's cost (negative: a refund). None for a new trip."""
    if proposal.kind == "flight_change":
        return sum(change_difference(proposal.plan, change) for change in proposal.changes)
    if proposal.kind == "trip_cancellation":
        return -proposal.total_cents
    return None


def _signed(cents: int) -> str:
    return f"+{euros(cents)}" if cents > 0 else euros(cents)


def done(proposal: Proposal, trip: Trip) -> str:
    """The sentence for the user once a proposal is confirmed."""
    simulated = SIMULATED_BY_KIND[proposal.kind]
    if proposal.kind == "trip_cancellation":
        return f"Your trip is cancelled, with a refund of {euros(trip.total_cents)}. {simulated}"
    if proposal.kind == "flight_change":
        [change, *more] = proposal.changes
        thing = _thing(change)
        if more:
            first = "Your trip update is sent to your manager for review." if proposal.requires_review else "Your trip is updated."
        elif change.previous is None:
            first = f"Your new {thing} is sent to your manager for review." if proposal.requires_review else f"Your {thing} is added."
        else:
            first = f"Your {thing} change is sent to your manager for review." if proposal.requires_review else f"Your {thing} is changed."
        return f"{first} The new trip total is {euros(trip.total_cents)} ({_signed(difference(proposal))}). {simulated}"
    first = "Your trip is booked" if trip.status == "booked" else "Sent to your manager for review"
    return f"{first}, confirmation {trip.confirmation_code}, total {euros(trip.total_cents)}. {simulated}"


def pending_line(proposal: Proposal) -> str:
    """What a pending proposal would do, for the model."""
    if proposal.kind == "flight_change":
        [change, *more] = proposal.changes
        thing, total = _thing(change), euros(proposal.total_cents)
        if more:
            does = " and ".join(f"{'changes' if c.previous else 'adds'} the {ITEM[c.item]}" for c in proposal.changes)
            return f"an update of trip {proposal.trip_id} that {does}, new total {total}"
        if change.previous is None:
            return f"adding {'an' if thing[0] in 'aeiou' else 'a'} {thing} to trip {proposal.trip_id}, new total {total}"
        return f"a {thing} change on trip {proposal.trip_id}, new total {total}"
    if proposal.kind == "trip_cancellation":
        return f"a cancellation of trip {proposal.trip_id}, refund {euros(proposal.total_cents)}"
    return f"a new trip, total {euros(proposal.total_cents)}"


def _thing(change: TripChange) -> str:
    """What a trip update is about, in words: "flight" or "hotel" when it replaces one, else what it adds ("return flight")."""
    if change.previous is None:
        return ITEM[change.item]
    return "hotel" if change.item == "hotel" else "flight"


def variant(proposal: Proposal) -> str:
    """What the proposal's card is drawn as: its kind or, for a trip update, what it changes or adds. Every channel picks its words by it."""
    if proposal.kind != "flight_change" or not proposal.changes:
        return proposal.kind
    [change, *more] = proposal.changes
    if more:
        return "trip_update"
    if change.previous is None:
        return f"add_{change.item}"
    return "hotel_change" if change.item == "hotel" else "flight_change"


def noun(proposal: Proposal) -> str:
    """The proposal in a sentence: "proposal", "flight change", "hotel change", "addition", "trip update" or "cancellation"."""
    return _NOUN[variant(proposal)]


def update_expense(plan: TripPlan, change: TripChange) -> str:
    """The expense line of one change's price difference. Never the trip's id: the user sees it."""
    previous, new = change.previous, getattr(plan, FIELD[change.item])
    if isinstance(new, HotelOffer):
        return f"Added hotel {new.name}" if previous is None else "Hotel change: price difference"
    if previous is None:
        return f"Added flight {new.origin}-{new.destination}"
    return f"Flight change {previous.origin}-{previous.destination}: fare difference"
