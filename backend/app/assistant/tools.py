"""The tools the model may call. Each one is thin: check the input, call a service.

The model sees only each function's name, its docstring and its parameters.
It never sees this code, so the docstring is the tool's real interface.

The model chooses the arguments, so they are checked here. A bad input is not a
crash: raising ModelRetry sends the message back to the model, which then asks
the user. Each message ends with what the model should do next.

The tools are `async def` although most await nothing: a plain `def` tool is run
in a worker thread, and when the model calls two tools in one step, two threads
would use the one SQLite connection at the same time. An async tool runs on the
event loop's single thread, like everything else that touches the database.
The one exception is search_flights' search itself, which touches no database:
it waits for the flight provider in a worker thread.
"""

import asyncio
from datetime import date

from pydantic_ai import ModelRetry, RunContext, ToolFailed

from app.assistant.deps import Deps
from app.domain.policy import check_flight, check_hotel
from app.services import airports
from app.services.airports import UnknownLocation
from app.services.booking import ProposeOutcome
from app.services.trip_rules import MAX_NIGHTS, BookingError


SECOND_SEARCH = (
    "Not searched: only one search per message, and this message already has one. Do not search again now. "
    "Present the options already found, ask the user to choose one, and search the next step only after they chose."
)


def _unknown(error: UnknownLocation) -> ModelRetry:
    return ModelRetry(f'Unknown location: "{error.text}" is not a city or airport code we know. Ask the user which city or airport they mean.')


def _refuse_second_search(ctx: RunContext[Deps]) -> None:
    # ToolFailed, not ModelRetry: the input was fine, so the refusal must not use up the model's retries and fail the turn.
    if ctx.deps.searched:
        raise ToolFailed(SECOND_SEARCH)


def _require_not_past(field: str, day: date, today: date) -> None:
    if day < today:
        raise ModelRetry(f"{field} {day.isoformat()} is in the past (today is {today.isoformat()}). Ask the user for a future date.")


async def search_flights(ctx: RunContext[Deps], origin: str, destination: str, day: date) -> list[dict]:
    """Search one-way flights on one day. Returns up to three labelled picks, each with a reason and its travel policy result.

    An empty list means no flights were found on that route that day: say so, offer another day or a nearby airport,
    and never invent a flight.
    A pick with "booked": true is already on one of the user's trips.

    Args:
        origin: City name or airport code the traveller leaves from, e.g. "Tel Aviv" or "TLV".
        destination: City name or airport code the traveller flies to.
        day: The departure date.
    """
    _refuse_second_search(ctx)
    _require_not_past("day", day, ctx.deps.today)
    # Set before the await, with no await since the check above: of calls made at once, only the first gets past it.
    ctx.deps.searched = True
    try:
        if airports.city_of(origin) == airports.city_of(destination):
            raise ModelRetry("Origin and destination are the same. Ask the user where they are travelling to.")
        # In a worker thread: a live search takes seconds and must not freeze other users. Only the search: the database stays on this thread.
        picks = await asyncio.to_thread(ctx.deps.catalog.flights, origin, destination, day)
    # Input sent back is no search: the model may correct it and search again in this turn.
    except UnknownLocation as error:
        ctx.deps.searched = False
        raise _unknown(error) from error
    except ModelRetry:
        ctx.deps.searched = False
        raise
    ctx.deps.booking.remember_offers(ctx.deps.user_id, [pick.offer for pick in picks])
    booked = ctx.deps.booking.booked_offer_ids(ctx.deps.user_id)
    return [{**pick.model_dump(mode="json"), "policy": check_flight(pick.offer).model_dump(), "booked": pick.offer.id in booked} for pick in picks]


async def search_hotels(ctx: RunContext[Deps], city: str, check_in: date, check_out: date) -> list[dict]:
    """Search hotels in a city for a stay. Returns up to three labelled picks, each with a reason and its travel policy result.

    A pick with "booked": true is already on one of the user's trips.

    Args:
        city: City name or airport code of the destination, e.g. "Berlin".
        check_in: First night of the stay.
        check_out: The day the traveller leaves the hotel. Must be after check_in.
    """
    _refuse_second_search(ctx)
    _require_not_past("check_in", check_in, ctx.deps.today)
    if check_out <= check_in:
        raise ModelRetry("check_out must be after check_in. Ask the user for the dates.")
    if (check_out - check_in).days > MAX_NIGHTS:
        raise ModelRetry(f"A hotel stay can be at most {MAX_NIGHTS} nights. Ask the user for shorter dates.")
    try:
        picks = ctx.deps.catalog.hotels(city, check_in, check_out)
    except UnknownLocation as error:
        raise _unknown(error) from error
    # No await since the check above: calls made at once share one event loop, so only the first gets here.
    ctx.deps.searched = True
    ctx.deps.booking.remember_offers(ctx.deps.user_id, [pick.offer for pick in picks])
    booked = ctx.deps.booking.booked_offer_ids(ctx.deps.user_id)
    return [{**pick.model_dump(mode="json"), "policy": check_hotel(pick.offer).model_dump(), "booked": pick.offer.id in booked} for pick in picks]


async def propose_trip(
    ctx: RunContext[Deps],
    flight_offer_id: str | None = None,
    return_flight_offer_id: str | None = None,
    hotel_offer_id: str | None = None,
    business_reason: str | None = None,
) -> dict:
    """Propose a trip for the user to confirm. This does not book anything.

    It creates a pending proposal; only the user's own confirmation books it.
    Give at least one offer id, exactly as it appears in this conversation's
    search results.

    Returns status "proposed" (with the proposal), "needs_reason" (a soft policy
    violation: ask the user why, then call again with business_reason) or
    "blocked" (a hard policy violation: it cannot be booked).

    Args:
        flight_offer_id: Id of the outbound flight offer, from search_flights.
        return_flight_offer_id: Id of the return flight offer, from search_flights.
        hotel_offer_id: Id of the hotel offer, from search_hotels.
        business_reason: The user's own words on why an out-of-policy offer is needed. Only when asked for.
    """
    try:
        outcome = ctx.deps.booking.propose_trip(
            ctx.deps.user_id, flight_offer_id, return_flight_offer_id, hotel_offer_id, business_reason
        )
    except BookingError as error:
        raise ModelRetry(str(error)) from error
    return _proposed(ctx, outcome, "propose_trip")


async def propose_trip_update(
    ctx: RunContext[Deps],
    trip_id: int,
    outbound_offer_id: str | None = None,
    return_flight_offer_id: str | None = None,
    hotel_offer_id: str | None = None,
    business_reason: str | None = None,
) -> dict:
    """Propose an update of a booked trip: one call adds or replaces several of its items (outbound flight, return flight, hotel), each one it is missing added and each one it has replaced. This does not change anything until the user confirms.

    Give every item that must move together in the same call (a later
    outbound and the later hotel dates it needs): one call is one proposal and
    one confirmation, so the trip is never left half-updated. Give each id
    exactly as it appears in a search result in this conversation:
    search_flights for the outbound (the trip's route) or the return (the
    reverse route), on the day the user wants; search_hotels for the hotel (in
    the trip's city, for nights between its flights). An item cannot be
    removed: only the whole trip can be cancelled. Returns the same statuses as
    propose_trip: "proposed", "needs_reason" or "blocked".

    Args:
        trip_id: Id of the trip, from the current state or get_my_trips.
        outbound_offer_id: Id of the new outbound flight, from search_flights.
        return_flight_offer_id: Id of the new return flight, from search_flights.
        hotel_offer_id: Id of the new hotel, from search_hotels.
        business_reason: The user's own words on why an out-of-policy offer is needed. Only when asked for.
    """
    try:
        outcome = ctx.deps.booking.propose_trip_update(
            ctx.deps.user_id, trip_id, outbound_offer_id, return_flight_offer_id, hotel_offer_id, business_reason
        )
    except BookingError as error:
        raise ModelRetry(str(error)) from error
    return _proposed(ctx, outcome, "propose_trip_update")


async def propose_trip_cancellation(ctx: RunContext[Deps], trip_id: int) -> dict:
    """Propose cancelling a booked trip. This does not cancel anything until the user confirms.

    It cancels the whole trip (all its flights and its hotel); it cannot cancel
    a single item. Returns status "proposed" with the proposal.

    Args:
        trip_id: Id of the trip, from the current state or get_my_trips.
    """
    try:
        outcome = ctx.deps.booking.propose_trip_cancellation(ctx.deps.user_id, trip_id)
    except BookingError as error:
        raise ModelRetry(str(error)) from error
    return _proposed(ctx, outcome, "propose_trip_cancellation")


def _proposed(ctx: RunContext[Deps], outcome: ProposeOutcome, tool_name: str) -> dict:
    """What a propose tool returns: the proposal's card, or why there is none and what to do next."""
    if outcome.status == "proposed":
        return {"status": "proposed", "proposal": ctx.deps.booking.card(ctx.deps.user_id, outcome.proposal.id)}
    violations = [{"rule": v.rule, "message": v.message} for v in outcome.violations]
    if outcome.status == "needs_reason":
        return {
            "status": "needs_reason", "violations": violations,
            "next": f"Ask the user for a business reason, then call {tool_name} again with business_reason.",
        }
    return {
        "status": "blocked", "violations": violations,
        "next": "Tell the user which rule blocks this and offer an in-policy alternative.",
    }


async def get_my_trips(ctx: RunContext[Deps]) -> list[dict]:
    """The user's booked trips, newest first. Empty when they have none.

    Each trip has its id, its status ("booked"; "sent_for_review" when it waits
    for manager review; "cancelled"), confirmation_code, total_cents and currency, and the booked
    outbound, return_flight and hotel offers (null when not part of the trip).
    """
    return ctx.deps.booking.trips(ctx.deps.user_id)


async def get_my_expenses(ctx: RunContext[Deps]) -> dict:
    """The user's expenses from booked trips: one per flight and per hotel stay, oldest first.

    Returns {"expenses": [...], "total_cents": ..., "currency": ...}. Each
    expense has its trip_id, description, amount_cents and currency. When the
    expenses are in more than one currency there is no single total: currency is
    null and total_cents is 0, so give a total per currency from the list.
    With no expenses, the list is empty, total_cents is 0 and currency is null.
    """
    return ctx.deps.booking.expenses(ctx.deps.user_id)
