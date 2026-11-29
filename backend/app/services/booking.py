"""Propose and confirm: the model may only propose; booking happens in confirm, which is plain code.

- propose_trip: snapshots offers this user was shown, applies the policy, and
  saves a pending proposal. It books nothing.
- confirm: the user's click. One transaction turns a pending, unexpired
  proposal into a trip and its expenses, from the stored snapshot. A second
  confirm (even a concurrent one) finds it no longer pending and books nothing.

Every call takes the user id from the channel, so a user only ever reaches
their own offers, proposals and trips. Nothing here is real: a "booking" is a
row in our database.
"""

import json
import secrets
import sqlite3
import string
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.domain.models import Expense, FlightOffer, HotelOffer, PolicyResult, Proposal, Trip, TripPlan
from app.domain.policy import check_flight, check_hotel, euros
from app.storage.bookings import Bookings

PROPOSAL_TTL = timedelta(minutes=30)

NOT_FOUND = "There is no such proposal."
SIMULATED = "This is a simulated booking; nothing was purchased."
CANCELLED = "Proposal cancelled."
_TRIP_STATUS = {"booked": "booked", "sent_for_review": "sent for manager review"}


class BookingError(Exception):
    """A proposal the model asked for cannot be made. The message says what the model should do next."""


@dataclass(frozen=True)
class ProposeOutcome:
    status: Literal["proposed", "needs_reason", "blocked"]
    violations: list[PolicyResult] = field(default_factory=list)
    proposal: Proposal | None = None  # only when "proposed"


@dataclass(frozen=True)
class ConfirmOutcome:
    status: Literal["confirmed", "already_confirmed", "not_pending", "not_found"]
    message: str  # a sentence for the user
    trip: Trip | None = None
    state: Literal["cancelled", "expired"] | None = None  # why it is not pending


@dataclass(frozen=True)
class CancelOutcome:
    status: Literal["cancelled", "already_cancelled", "not_pending", "not_found"]
    message: str


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    # One fixed format (always with microseconds), so the database can compare times as text.
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _proposal(row: sqlite3.Row) -> Proposal:
    return Proposal.model_validate(
        {**dict(row), "plan": json.loads(row["plan_json"]), "violations": json.loads(row["violations_json"])}
    )


def _trip(row: sqlite3.Row) -> Trip:
    return Trip.model_validate({**dict(row), "plan": json.loads(row["plan_json"])})


def _items(plan: TripPlan) -> list[tuple[str, int]]:
    """Each booked item as an expense: (description, amount in cents)."""
    items = [
        (f"Flight {f.origin}-{f.destination}, {f.airline} {f.flight_number}", f.price_cents)
        for f in (plan.outbound, plan.return_flight) if f
    ]
    if hotel := plan.hotel:
        nights = (hotel.check_out - hotel.check_in).days
        items.append((f"Hotel {hotel.name}, {nights} night{'' if nights == 1 else 's'}", hotel.total_cents))
    return items


def _describe(plan: TripPlan) -> str:
    parts = [
        f"{label} {f.origin}-{f.destination} {f.depart_at:%Y-%m-%d %H:%M} ({f.airline} {f.flight_number})"
        for label, f in (("flight", plan.outbound), ("return flight", plan.return_flight)) if f
    ]
    if hotel := plan.hotel:
        parts.append(f"hotel {hotel.name} {hotel.check_in} to {hotel.check_out}")
    return "; ".join(parts)


def _confirmation_code() -> str:
    return "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))


class Booking:
    def __init__(self, store: Bookings, now: Callable[[], datetime] = _utc_now) -> None:
        self._store = store
        self._now = now

    def remember_offers(self, user_id: str, offers: list[FlightOffer | HotelOffer]) -> None:
        """Remember the offers a search showed this user, so a proposal can use them by id."""
        rows = [(o.id, "flight" if isinstance(o, FlightOffer) else "hotel", o.model_dump_json()) for o in offers]
        self._store.remember_offers(user_id, rows, _iso(self._now()))

    def propose_trip(
        self,
        user_id: str,
        flight_offer_id: str | None = None,
        return_flight_offer_id: str | None = None,
        hotel_offer_id: str | None = None,
        business_reason: str | None = None,
    ) -> ProposeOutcome:
        """Check the policy and save a pending proposal. Raises BookingError for ids the user was not shown."""
        if flight_offer_id is None and return_flight_offer_id is None and hotel_offer_id is None:
            raise BookingError("Give at least one offer id (a flight, a return flight or a hotel). Search first and use an id from the results.")
        plan = TripPlan(
            outbound=self._seen(user_id, flight_offer_id, FlightOffer),
            return_flight=self._seen(user_id, return_flight_offer_id, FlightOffer),
            hotel=self._seen(user_id, hotel_offer_id, HotelOffer),
        )
        offers = [o for o in (plan.outbound, plan.return_flight, plan.hotel) if o]
        currencies = sorted({o.currency for o in offers})
        if len(currencies) > 1:
            raise BookingError(f"These offers are in different currencies ({', '.join(currencies)}); a trip uses one. Search again and pick offers in one currency.")

        results = [check_flight(f) for f in (plan.outbound, plan.return_flight) if f]
        results += [check_hotel(plan.hotel)] if plan.hotel else []
        violations = [r for r in results if r.level != "ok"]
        if any(v.level == "hard" for v in violations):
            return ProposeOutcome("blocked", violations)
        reason = (business_reason or "").strip() or None
        if violations and reason is None:
            return ProposeOutcome("needs_reason", violations)

        now = self._now()
        proposal = Proposal(
            id=secrets.token_urlsafe(16), user_id=user_id, kind="trip", status="pending", plan=plan,
            total_cents=sum(o.price_cents if isinstance(o, FlightOffer) else o.total_cents for o in offers),
            currency=currencies[0], requires_review=bool(violations),
            business_reason=reason if violations else None, violations=violations,
            created_at=now, expires_at=now + PROPOSAL_TTL, decided_at=None, trip_id=None,
        )
        self._store.add_proposal({
            **proposal.model_dump(include={"id", "user_id", "kind", "status", "total_cents", "currency", "business_reason"}),
            "plan_json": plan.model_dump_json(),
            "requires_review": int(proposal.requires_review),
            "violations_json": json.dumps([v.model_dump() for v in violations]),
            "created_at": _iso(proposal.created_at),
            "expires_at": _iso(proposal.expires_at),
        })
        return ProposeOutcome("proposed", violations, proposal)

    def confirm(self, user_id: str, proposal_id: str) -> ConfirmOutcome:
        """Book the proposal's snapshot, once. Never calls a model or a provider."""
        row = self._store.proposal(user_id, proposal_id)
        if row is None:
            return ConfirmOutcome("not_found", NOT_FOUND)
        proposal = _proposal(row)
        trip_id = self._store.confirm(
            user_id, proposal_id, now=_iso(self._now()),
            trip={
                "status": "sent_for_review" if proposal.requires_review else "booked",
                "plan_json": row["plan_json"],  # the snapshot, as stored
                "total_cents": proposal.total_cents,
                "currency": proposal.currency,
                "confirmation_code": _confirmation_code(),
            },
            expenses=[
                {"description": description, "amount_cents": amount, "currency": proposal.currency}
                for description, amount in _items(proposal.plan)
            ],
        )
        if trip_id is not None:
            trip = _trip(self._store.trip(user_id, trip_id))
            first = "Booked." if trip.status == "booked" else "Sent for manager review."
            return ConfirmOutcome(
                "confirmed", f"{first} Confirmation {trip.confirmation_code}. Total {euros(trip.total_cents)}. {SIMULATED}", trip
            )
        # Nothing was confirmed: see what happened to it first (another confirm, a cancel, or the clock).
        proposal = _proposal(self._store.proposal(user_id, proposal_id))
        if proposal.status == "confirmed":
            trip = _trip(self._store.trip(user_id, proposal.trip_id))
            return ConfirmOutcome("already_confirmed", f"This proposal is already confirmed (confirmation {trip.confirmation_code}).", trip)
        if proposal.status == "cancelled":
            return ConfirmOutcome("not_pending", "This proposal was cancelled, so it cannot be confirmed. Ask for a new one.", state="cancelled")
        return ConfirmOutcome("not_pending", "This proposal expired, so it cannot be confirmed. Ask for a new one.", state="expired")

    def cancel(self, user_id: str, proposal_id: str) -> CancelOutcome:
        """Cancel a pending proposal. Cancelling twice is fine; a confirmed trip is not cancelled here."""
        if self._store.cancel(user_id, proposal_id, _iso(self._now())):
            return CancelOutcome("cancelled", CANCELLED)
        row = self._store.proposal(user_id, proposal_id)
        if row is None:
            return CancelOutcome("not_found", NOT_FOUND)
        if row["status"] == "cancelled":
            return CancelOutcome("already_cancelled", CANCELLED)
        return CancelOutcome("not_pending", "This proposal is already confirmed, so it cannot be cancelled here.")

    def card(self, user_id: str, proposal_id: str) -> dict | None:
        """The proposal as a card, from its current row. None when this user has no such proposal."""
        row = self._store.proposal(user_id, proposal_id)
        if row is None:
            return None
        proposal = _proposal(row)
        trip = _trip(self._store.trip(user_id, proposal.trip_id)) if proposal.trip_id else None
        status = proposal.status
        if status == "pending" and proposal.expires_at <= self._now():
            status = "expired"
        elif status == "confirmed" and proposal.requires_review:
            status = "sent_for_review"
        return {
            "kind": "trip_proposal",
            "proposal_id": proposal.id,
            "status": status,
            **proposal.plan.model_dump(mode="json"),  # outbound, return_flight, hotel
            "total_cents": proposal.total_cents,
            "currency": proposal.currency,
            "policy": {
                "level": "soft" if proposal.violations else "ok",
                "violations": [{"rule": v.rule, "message": v.message} for v in proposal.violations],
            },
            "business_reason": proposal.business_reason,
            "expires_at": proposal.expires_at.isoformat(),
            "confirmation_code": trip.confirmation_code if trip else None,
            "simulated": True,
        }

    def state_for(self, user_id: str) -> str:
        """The user's trips and live pending proposals, in plain lines for the model. Empty when there are none."""
        now = self._now()
        trips = [_trip(row) for row in self._store.trips(user_id)]
        pending = [p for p in map(_proposal, self._store.pending_proposals(user_id)) if p.expires_at > now]
        lines = []
        if trips:
            lines.append("Trips:")
            lines += [
                f"- Trip {t.id}: {_describe(t.plan)}. Status: {_TRIP_STATUS[t.status]}. "
                f"Total {euros(t.total_cents)}. Confirmation {t.confirmation_code}."
                for t in trips
            ]
        if pending:
            lines.append("Pending proposals (not booked until the user confirms):")
            lines += [
                f"- Proposal {p.id}: total {euros(p.total_cents)}, expires {p.expires_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC."
                for p in pending
            ]
        return "\n".join(lines)

    def trips(self, user_id: str) -> list[dict]:
        """This user's trips, newest first, each with the offers it booked (the stored snapshot)."""
        return [
            {**trip.model_dump(mode="json", exclude={"user_id", "plan"}), **trip.plan.model_dump(mode="json")}
            for trip in map(_trip, reversed(self._store.trips(user_id)))
        ]

    def expenses(self, user_id: str) -> dict:
        """This user's expenses, oldest first, and their total.

        There is one total only when every expense is in one currency. Otherwise
        (or with no expenses) currency is None and total_cents is 0: it adds up none of them.
        """
        expenses = [
            Expense.model_validate(dict(row)).model_dump(mode="json", exclude={"user_id"}) for row in self._store.expenses(user_id)
        ]
        currencies = {e["currency"] for e in expenses}
        currency = currencies.pop() if len(currencies) == 1 else None
        total = sum(e["amount_cents"] for e in expenses) if currency else 0
        return {"expenses": expenses, "total_cents": total, "currency": currency}

    def newest_pending(self, user_id: str) -> str | None:
        """The id of this user's newest proposal still pending in the table, or None."""
        rows = self._store.pending_proposals(user_id)
        return rows[0]["id"] if rows else None

    def _seen(
        self, user_id: str, offer_id: str | None, offer_type: type[FlightOffer] | type[HotelOffer]
    ) -> FlightOffer | HotelOffer | None:
        """The offer with this id that a search showed this user, or None for no id."""
        if offer_id is None:
            return None
        kind = "flight" if offer_type is FlightOffer else "hotel"
        row = self._store.offer(user_id, offer_id)
        if row is None or row["kind"] != kind:
            raise BookingError(f'"{offer_id}" is not a {kind} offer from your search results. Search again and use an id from the results.')
        return offer_type.model_validate_json(row["offer_json"])
