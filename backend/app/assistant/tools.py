"""The tools the model may call. Each one is thin: check the input, call a service.

The model sees only each function's name, its docstring and its parameters.
It never sees this code, so the docstring is the tool's real interface.

The model chooses the arguments, so they are checked here. A bad input is not a
crash: raising ModelRetry sends the message back to the model, which then asks
the user. Each message ends with what the model should do next.

The tools are `async def` although they await nothing: a plain `def` tool is run
in a worker thread, and when the model calls two tools in one step, two threads
would use the one SQLite connection at the same time. An async tool runs on the
event loop's single thread, like everything else that touches the database.
"""

from datetime import date

from pydantic_ai import ModelRetry, RunContext

from app.assistant.deps import Deps
from app.domain.policy import check_flight, check_hotel
from app.services import airports
from app.services.airports import UnknownLocation
from app.services.booking import BookingError


def _unknown(error: UnknownLocation) -> ModelRetry:
    return ModelRetry(f'Unknown location: "{error.text}". Ask the user which city or airport they mean.')


def _require_not_past(field: str, day: date, today: date) -> None:
    if day < today:
        raise ModelRetry(f"{field} {day.isoformat()} is in the past (today is {today.isoformat()}). Ask the user for a future date.")


async def search_flights(ctx: RunContext[Deps], origin: str, destination: str, day: date) -> list[dict]:
    """Search one-way flights on one day. Returns up to three labelled picks, each with a reason and its travel policy result.

    Args:
        origin: City name or airport code the traveller leaves from, e.g. "Tel Aviv" or "TLV".
        destination: City name or airport code the traveller flies to.
        day: The departure date.
    """
    _require_not_past("day", day, ctx.deps.today)
    try:
        if airports.city_of(origin) == airports.city_of(destination):
            raise ModelRetry("Origin and destination are the same. Ask the user where they are travelling to.")
        picks = ctx.deps.catalog.flights(origin, destination, day)
    except UnknownLocation as error:
        raise _unknown(error) from error
    ctx.deps.booking.remember_offers(ctx.deps.user_id, [pick.offer for pick in picks])
    return [{**pick.model_dump(mode="json"), "policy": check_flight(pick.offer).model_dump()} for pick in picks]


async def search_hotels(ctx: RunContext[Deps], city: str, check_in: date, check_out: date) -> list[dict]:
    """Search hotels in a city for a stay. Returns up to three labelled picks, each with a reason and its travel policy result.

    Args:
        city: City name or airport code of the destination, e.g. "Berlin".
        check_in: First night of the stay.
        check_out: The day the traveller leaves the hotel. Must be after check_in.
    """
    _require_not_past("check_in", check_in, ctx.deps.today)
    if check_out <= check_in:
        raise ModelRetry("check_out must be after check_in. Ask the user for the dates.")
    try:
        picks = ctx.deps.catalog.hotels(city, check_in, check_out)
    except UnknownLocation as error:
        raise _unknown(error) from error
    ctx.deps.booking.remember_offers(ctx.deps.user_id, [pick.offer for pick in picks])
    return [{**pick.model_dump(mode="json"), "policy": check_hotel(pick.offer).model_dump()} for pick in picks]


async def propose_trip(
    ctx: RunContext[Deps],
    flight_offer_id: str | None = None,
    return_flight_offer_id: str | None = None,
    hotel_offer_id: str | None = None,
    business_reason: str | None = None,
) -> dict:
    """Propose a trip for the user to confirm. This does not book anything.

    It creates a pending proposal, shown to the user with a Confirm button; only
    the user's click books it. Give at least one offer id, exactly as it appears
    in this conversation's search results.

    Returns status "proposed" (with the proposal), "needs_reason" (a soft policy
    violation: ask the user why, then call again with business_reason) or
    "blocked" (a hard policy violation: it cannot be booked).

    Args:
        flight_offer_id: Id of the outbound flight offer, from search_flights.
        return_flight_offer_id: Id of the return flight offer, from search_flights.
        hotel_offer_id: Id of the hotel offer, from search_hotels.
        business_reason: The user's own words on why an out-of-policy offer is needed. Only when asked for.
    """
    booking = ctx.deps.booking
    try:
        outcome = booking.propose_trip(
            ctx.deps.user_id, flight_offer_id, return_flight_offer_id, hotel_offer_id, business_reason
        )
    except BookingError as error:
        raise ModelRetry(str(error)) from error
    if outcome.status == "proposed":
        return {"status": "proposed", "proposal": booking.card(ctx.deps.user_id, outcome.proposal.id)}
    violations = [{"rule": v.rule, "message": v.message} for v in outcome.violations]
    if outcome.status == "needs_reason":
        return {
            "status": "needs_reason", "violations": violations,
            "next": "Ask the user for a business reason, then call propose_trip again with business_reason.",
        }
    return {
        "status": "blocked", "violations": violations,
        "next": "Tell the user which rule blocks this and offer an in-policy alternative.",
    }
