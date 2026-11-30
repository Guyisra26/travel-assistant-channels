"""The data types of the travel domain. Plain data: no database, no model, no HTTP.

Money is always integer cents plus a currency code, never a float.
"""

from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, computed_field, model_validator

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


class FlightOffer(Frozen):
    id: str
    origin: str  # airport code
    destination: str  # airport code
    depart_at: datetime
    arrive_at: datetime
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
        if self.arrive_at <= self.depart_at:
            raise ValueError("arrive_at must be after depart_at")
        return self

    @computed_field
    @property
    def duration_minutes(self) -> int:
        """arrive_at minus depart_at. Computed, so every dump shows it and no stored row needs it."""
        # shortcut: assumes both times are on one clock (true of fallback offers); use zoned times once offers carry them.
        return int((self.arrive_at - self.depart_at).total_seconds() // 60)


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


class FlightChange(Frozen):
    """Which flight of a trip a change replaces, and the flight it replaces."""

    leg: Literal["outbound", "return"]
    previous: FlightOffer


class Proposal(Frozen):
    """What the model proposed and only the user can confirm: a new trip, a flight change or a trip's cancellation.

    "Expired" is computed from expires_at. `plan` is the trip as it will be
    (for a cancellation: as it is), and `trip_id` the trip a change or a
    cancellation acts on.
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
    change: FlightChange | None = None  # only for a flight change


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
