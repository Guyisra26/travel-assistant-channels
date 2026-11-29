"""The tools the model may call. Each one is thin: check the input, call a service.

The model sees only each function's name, its docstring and its parameters.
It never sees this code, so the docstring is the tool's real interface.

The model chooses the arguments, so they are checked here. A bad input is not a
crash: raising ModelRetry sends the message back to the model, which then asks
the user. Each message ends with what the model should do next.
"""

from datetime import date

from pydantic_ai import ModelRetry, RunContext

from app.assistant.deps import Deps
from app.services import airports
from app.services.airports import UnknownLocation


def _unknown(error: UnknownLocation) -> ModelRetry:
    return ModelRetry(f'Unknown location: "{error.text}". Ask the user which city or airport they mean.')


def _require_not_past(field: str, day: date, today: date) -> None:
    if day < today:
        raise ModelRetry(f"{field} {day.isoformat()} is in the past (today is {today.isoformat()}). Ask the user for a future date.")


def search_flights(ctx: RunContext[Deps], origin: str, destination: str, day: date) -> list[dict]:
    """Search one-way flights on one day. Returns up to three picks: best overall, most convenient, cheapest.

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
    return [pick.model_dump(mode="json") for pick in picks]


def search_hotels(ctx: RunContext[Deps], city: str, check_in: date, check_out: date) -> list[dict]:
    """Search hotels in a city for a stay. Returns up to three picks: best overall, most convenient, cheapest.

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
    return [pick.model_dump(mode="json") for pick in picks]
