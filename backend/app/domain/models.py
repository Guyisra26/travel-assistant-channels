"""The data types of the travel domain. Plain data: no database, no model, no HTTP.

Money is always integer cents plus a currency code, never a float.
"""

from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict

Source = Literal["live", "fallback"]
PickLabel = Literal["best_overall", "most_convenient", "cheapest", "alternative"]


class Frozen(BaseModel):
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
