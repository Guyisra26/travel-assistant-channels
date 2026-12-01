"""The data types of the travel domain. Plain data: no database, no model, no HTTP.

Money is always integer cents plus a currency code, never a float.
"""

from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

Source = Literal["live", "fallback"]
PickLabel = Literal["best_overall", "most_convenient", "cheapest", "alternative"]


class Frozen(BaseModel):
    # Unknown keys are ignored (pydantic's default): stored JSON with or without a computed field still loads.
    model_config = ConfigDict(frozen=True)


class Airport(Frozen):
    code: str  # IATA code, e.g. "BER"
    city: str
    country: str
    lat: float
    lng: float


def _clock_minutes(data: dict) -> int:
    """arrive_at minus depart_at: the duration when both times are on one clock, as in generated offers."""
    depart, arrive = data["depart_at"], data["arrive_at"]
    if (depart.tzinfo is None) != (arrive.tzinfo is None):
        return 0  # they cannot be subtracted; the validator says why the offer is wrong
    return int((arrive - depart).total_seconds() // 60)


class FlightOffer(Frozen):
    id: str
    origin: str  # airport code
    destination: str  # airport code
    # Each is the local time at its own airport, with no zone: what the traveller reads on the ticket.
    depart_at: datetime
    arrive_at: datetime
    # Gate to gate. A live offer brings it (its two clocks may be in different zones); a stored row without it gets the clock difference.
    duration_minutes: int = Field(default_factory=_clock_minutes)
    airline: str
    flight_number: str
    stops: int
    cabin: Literal["economy", "business"]
    price_cents: int
    currency: str
    source: Source

    @model_validator(mode="after")
    def _lands_after_it_departs(self) -> "FlightOffer":
        # Checked first: comparing a time that has a zone with one that has none raises TypeError, not a validation error.
        if (self.depart_at.tzinfo is None) != (self.arrive_at.tzinfo is None):
            raise ValueError("depart_at and arrive_at must both have a time zone or neither")
        if self.source == "live":
            # Two local clocks: a westbound flight may land at the same or an earlier time than it left.
            if self.duration_minutes <= 0:
                raise ValueError("duration_minutes must be positive")
        elif self.arrive_at <= self.depart_at:
            raise ValueError("arrive_at must be after depart_at")
        return self


class HotelOffer(Frozen):
    id: str
    name: str
    city: str
    check_in: date
    check_out: date
    nightly_cents: int
    total_cents: int
    currency: str
    rating: float
    distance_to_center_km: float
    lat: float | None
    lng: float | None
    source: Source


OfferT = TypeVar("OfferT", FlightOffer, HotelOffer)


class Pick(Frozen, Generic[OfferT]):
    """One recommended offer: why it was picked, in a label and a sentence."""

    label: PickLabel
    reason: str
    offer: OfferT


class PolicyResult(Frozen):
    """What the travel policy says about one offer. `rule` and `message` are None when it is "ok"."""

    level: Literal["ok", "soft", "hard"]
    rule: str | None = None
    message: str | None = None


class TripPlan(Frozen):
    """The snapshot of the offers a proposal is for. Confirm books exactly this, never a new search."""

    outbound: FlightOffer | None = None
    return_flight: FlightOffer | None = None
    hotel: HotelOffer | None = None


class TripChange(Frozen):
    """One item of a booked trip an update sets, and the offer it replaces (None: the trip had none, so it is added)."""

    # "leg": the name it was stored under when only a flight could be changed.
    item: Literal["outbound", "return", "hotel"] = Field(validation_alias=AliasChoices("item", "leg"))
    previous: FlightOffer | HotelOffer | None


class Proposal(Frozen):
    """What the model proposed and only the user can confirm: a new trip, an update of a trip or a trip's cancellation.

    "Expired" is computed from expires_at. `plan` is the trip as it will be
    (for a cancellation: as it is), and `trip_id` the trip an update or a
    cancellation acts on. An update of a trip (flights or its hotel, added or
    replaced, one or several in one proposal) has the kind "flight_change": the stored table only allows that name.
    """

    id: str
    user_id: str
    kind: Literal["trip", "flight_change", "trip_cancellation"]
    status: Literal["pending", "confirmed", "cancelled"]
    plan: TripPlan
    total_cents: int
    currency: str
    requires_review: bool  # soft violations with a business reason: the trip is sent for manager review
    business_reason: str | None
    violations: list[PolicyResult]
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    trip_id: int | None
    changes: list[TripChange] = []  # only for an update of a trip: one per item it sets, in trip order


class Trip(Frozen):
    id: int
    user_id: str
    status: Literal["booked", "sent_for_review", "cancelled"]
    plan: TripPlan
    total_cents: int
    currency: str
    confirmation_code: str
    created_at: datetime


class Expense(Frozen):
    id: int
    user_id: str
    trip_id: int
    description: str
    amount_cents: int
    currency: str
    created_at: datetime
