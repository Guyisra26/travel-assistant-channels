"""The checks that a plan is a trip a person can take: one route, in order, in one city, from now on.

Each check raises BookingError with what the model should do next; `now` is passed in, so the caller's clock decides.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from app.domain.models import FlightOffer, HotelOffer, Trip, TripPlan
from app.services import airports
from app.services.airports import UnknownLocation

MAX_NIGHTS = 30  # the longest hotel stay one trip may book

SEARCH_HOTELS_AGAIN = "Search hotels for the dates of the flights and use an id from the results."
FIELD = {"outbound": "outbound", "return": "return_flight", "hotel": "hotel"}  # a trip update's item: its field in TripPlan
ITEM = {"outbound": "outbound flight", "return": "return flight", "hotel": "hotel"}


class BookingError(Exception):
    """A proposal the model asked for cannot be made. The message says what the model should do next."""


def utc(moment: datetime) -> datetime:
    # shortcut: offer times are the airport's local time with no zone, read here as UTC (a few hours off); use the zone once offers carry one.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def city(code: str) -> str:
    try:
        return airports.city_of(code)
    except UnknownLocation:  # a live provider may fly to an airport we have no city for
        return code


def check_order(plan: TripPlan, advice: Callable[[str, str], str | None] = lambda *clashing: None) -> None:
    """Raise BookingError unless the return departs after the outbound lands and the hotel stay is within the flights' days.

    Each message ends with what to search for instead; `advice`, given the two items that clash, may say it instead.
    """
    out, back, hotel = plan.outbound, plan.return_flight, plan.hotel
    if out and back and utc(back.depart_at) <= utc(out.arrive_at):
        raise BookingError(
            f"The return flight departs {back.depart_at:%Y-%m-%d %H:%M}, before the outbound lands ({out.arrive_at:%Y-%m-%d %H:%M}). "
            + (advice("outbound", "return") or "Ask the user for the return date, then search again.")
        )
    if hotel and out and hotel.check_in < out.depart_at.date():
        raise BookingError(
            f"The hotel's check-in {hotel.check_in} is before the outbound flight ({out.depart_at:%Y-%m-%d}). "
            + (advice("outbound", "hotel") or SEARCH_HOTELS_AGAIN)
        )
    if hotel and back and hotel.check_out > back.depart_at.date():
        raise BookingError(
            f"The hotel's check-out {hotel.check_out} is after the return flight ({back.depart_at:%Y-%m-%d}). "
            + (advice("return", "hotel") or SEARCH_HOTELS_AGAIN)
        )


def update_advice(trip: Trip, new: dict[str, FlightOffer | HotelOffer], clashing: tuple[str, str]) -> str | None:
    """What to do when a trip update breaks the trip's order: search the new item again, or move the booked item it clashes with too.

    None when both items that clash are new: they do not fit each other, so the rule's own ending says what to do.
    """
    mine = [i for i in clashing if i in new]
    if len(mine) != 1:
        return None
    [item], [other] = mine, [i for i in clashing if i not in new]
    offer, booked = new[item], getattr(trip.plan, FIELD[other])
    if item == "hotel":
        instead = SEARCH_HOTELS_AGAIN
    else:
        # The other item stays as booked, so a new flight that breaks the order is too late (outbound) or too early (return).
        when = "an earlier" if item == "outbound" else "a later"
        instead = f"Search {offer.origin}-{offer.destination} flights for {when} time that fits the rest of trip {trip.id}, and use an id from the results."
    search = f"hotels in {booked.city}" if other == "hotel" else f"{booked.origin}-{booked.destination} flights"
    return f"{instead} Or move the {ITEM[other]} too: search {search} for the new dates and give every new id in one propose_trip_update call."


def check_trip(plan: TripPlan, now: datetime) -> None:
    """Raise BookingError unless the plan is one trip a person can still take: in order, in one city, from now on."""
    out, back, hotel = plan.outbound, plan.return_flight, plan.hotel
    if out and back:
        if out.id == back.id:
            raise BookingError(
                f"The outbound and the return flight are the same offer ({out.id}). "
                f"Search flights {out.destination}-{out.origin} on the return date and use an id from the results."
            )
        # By city, not airport: flying out to Paris CDG and back from Paris ORY is one round trip.
        if (city(back.origin), city(back.destination)) != (city(out.destination), city(out.origin)):
            raise BookingError(
                f"The return flight is {back.origin}-{back.destination}, but the outbound is {out.origin}-{out.destination}. "
                f"Search flights {out.destination}-{out.origin} on the return date and use an id from the results."
            )
    for f in (out, back):
        if f and utc(f.depart_at) <= now:
            raise BookingError(
                f"The flight {f.origin}-{f.destination} of {f.depart_at:%Y-%m-%d %H:%M} already departed. "
                "Search flights for a later day and use an id from the results."
            )
    check_order(plan)
    if hotel:
        check_stay(hotel, airports.city_of(out.destination) if out else None, now)


def check_new_flight(trip: Trip, plan: TripPlan, item: str, old: FlightOffer | None, new: FlightOffer, now: datetime) -> None:
    """Raise BookingError unless `new` can be the trip's `item` flight: not departed, on the route the rest of `plan` (the trip as it will be) needs."""
    if old and utc(old.depart_at) <= now:
        raise BookingError(f"The {item} flight of trip {trip.id} already departed, so it cannot be changed. Tell the user.")
    if old and new.id == old.id:
        raise BookingError(f"{new.id} is already the {item} flight of trip {trip.id}. Ask the user which other flight they want.")
    if utc(new.depart_at) <= now:
        raise BookingError(
            f"The new flight already departed ({new.depart_at:%Y-%m-%d %H:%M}). Search flights for a later day and use an id from the results."
        )
    # By city, as in check_trip: a flight to Paris CDG fits a trip that flies back from Paris ORY.
    origin, destination = city(new.origin), city(new.destination)
    other, hotel = plan.return_flight if item == "outbound" else plan.outbound, plan.hotel
    if old:  # the rest of the trip fits the old flight, so the new one keeps its route
        if (origin, destination) != (city(old.origin), city(old.destination)):
            raise BookingError(
                f"The new flight is {new.origin}-{new.destination}, but the {item} flight of trip {trip.id} is "
                f"{old.origin}-{old.destination}. Search flights on the same route and use an id from the results."
            )
        return
    if other and (origin, destination) != (city(other.destination), city(other.origin)):  # an added flight is the other one's reverse
        raise BookingError(
            f"The new flight is {new.origin}-{new.destination}, but the other flight of trip {trip.id} is "
            f"{other.origin}-{other.destination}. Search flights {other.destination}-{other.origin} and use an id from the results."
        )
    # Checked even next to the other flight: that one may be new in the same update, so not yet checked against the hotel.
    if hotel:  # an added outbound lands in the hotel's city; an added return leaves from it
        where = destination if item == "outbound" else origin
        if where != hotel.city:
            verb, preposition = ("lands in", "to") if item == "outbound" else ("leaves from", "from")
            raise BookingError(
                f"The new flight {verb} {where}, but the hotel of trip {trip.id} is in {hotel.city}. "
                f"Search flights {preposition} {hotel.city} and use an id from the results."
            )


def check_new_hotel(trip: Trip, plan: TripPlan, old: HotelOffer | None, new: HotelOffer, now: datetime) -> None:
    """Raise BookingError unless `new` can be the trip's hotel: the current stay has not started, and the new one fits the city of `plan` (the trip as it will be)."""
    if old and old.check_in < now.astimezone(UTC).date():
        raise BookingError(f"The hotel stay of trip {trip.id} already started, so it cannot be changed. Tell the user.")
    if old and new.id == old.id:
        raise BookingError(f"{new.id} is already the hotel of trip {trip.id}. Ask the user which other hotel they want.")
    out, back = plan.outbound, plan.return_flight
    check_stay(new, city(out.destination) if out else city(back.origin) if back else None, now)


def check_stay(hotel: HotelOffer, city: str | None, now: datetime) -> None:
    """Raise BookingError unless the stay is 1 to MAX_NIGHTS nights, checks in today or later, and is in `city` (when the trip has one)."""
    nights = (hotel.check_out - hotel.check_in).days
    if nights < 1:
        raise BookingError(
            f"The hotel's check-out {hotel.check_out} is not after its check-in {hotel.check_in}. Search hotels again with the user's dates."
        )
    if nights > MAX_NIGHTS:
        raise BookingError(f"The hotel stay is {nights} nights; at most {MAX_NIGHTS} nights can be booked. Ask the user for shorter dates.")
    if hotel.check_in < now.astimezone(UTC).date():
        raise BookingError(f"The hotel's check-in {hotel.check_in} is in the past. Ask the user for new dates.")
    if city and hotel.city != city:
        raise BookingError(f"The hotel is in {hotel.city}, but the trip goes to {city}. Search hotels in {city} and use an id from the results.")
