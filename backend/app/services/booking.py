"""Propose and confirm: the model may only propose; booking happens in confirm, which is plain code.

- propose_trip: snapshots offers this user was shown, applies the policy, and
  saves a pending proposal. It books nothing.
- propose_trip_update / propose_trip_cancellation: the same, for one of the
  user's trips (add or replace its flights and its hotel, several in one
  proposal; cancel it). They change and cancel nothing.
- confirm: the user's click. One transaction turns a pending, unexpired
  proposal into a trip and its expenses (or applies the change or the
  cancellation to its trip), from the stored snapshot. A second confirm (even a
  concurrent one) finds it no longer pending and does nothing.

Every call takes the user id from the channel, so a user only ever reaches
their own offers, proposals and trips. Nothing here is real: a "booking" is a
row in our database.
"""

import json
import secrets
import sqlite3
import string
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Literal

from app.domain.models import Expense, FlightOffer, HotelOffer, PolicyResult, Proposal, Trip, TripChange, TripPlan
from app.domain.policy import check_flight, check_hotel, euros
from app.services.trip_rules import (
    FIELD,
    BookingError,
    check_new_flight,
    check_new_hotel,
    check_order,
    check_trip,
    update_advice,
    utc,
)
from app.services.trip_text import (
    change_difference,
    describe,
    difference,
    done,
    items,
    noun,
    pending_line,
    price,
    trip_dates,
    trip_title,
    update_expense,
    variant,
)
from app.storage.bookings import Bookings

PROPOSAL_TTL = timedelta(minutes=30)

NOT_FOUND = "There is no such proposal."
CANCELLED = "Proposal cancelled."
_TRIP_STATUS = {"booked": "booked", "sent_for_review": "sent for manager review", "cancelled": "cancelled"}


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
    change = json.loads(row["change_json"]) if row["change_json"] else []
    # A row saved before an update could set several items holds its one change as an object, not a list.
    changes = change if isinstance(change, list) else [change]
    return Proposal.model_validate(
        {**dict(row), "plan": json.loads(row["plan_json"]), "violations": json.loads(row["violations_json"]), "changes": changes}
    )


def _trip(row: sqlite3.Row) -> Trip:
    return Trip.model_validate({**dict(row), "plan": json.loads(row["plan_json"])})


def _starts(plan: TripPlan) -> datetime:
    """When the trip begins: its first flight's departure or, with no flight, the start of the hotel's check-in day."""
    departures = [utc(f.depart_at) for f in (plan.outbound, plan.return_flight) if f]
    return min(departures) if departures else datetime.combine(plan.hotel.check_in, time(), UTC)


def _until(offer: FlightOffer | HotelOffer) -> datetime:
    """When an item can no longer be booked or changed: a flight's departure, or the end of a hotel's check-in day."""
    if isinstance(offer, FlightOffer):
        return utc(offer.depart_at)
    return datetime.combine(offer.check_in + timedelta(days=1), time(), UTC)


def _bookable_until(plan: TripPlan) -> datetime:
    """When a new trip can no longer be booked: its first flight's departure or, with no flight, the end of the hotel's check-in day."""
    departures = [utc(f.depart_at) for f in (plan.outbound, plan.return_flight) if f]
    return min(departures) if departures else _until(plan.hotel)


def _offer_ids(plan: TripPlan) -> tuple[str | None, ...]:
    """What makes two plans the same trip: the same outbound, return and hotel offers."""
    return tuple(o.id if o else None for o in (plan.outbound, plan.return_flight, plan.hotel))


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
        ids = _offer_ids(plan)
        for trip in map(_trip, self._store.trips(user_id)):
            if trip.status != "cancelled" and _offer_ids(trip.plan) == ids:
                raise BookingError(
                    f"This exact trip is already booked (confirmation {trip.confirmation_code}). "
                    "Tell the user it is already booked; do not propose it again."
                )
        check_trip(plan, self._now())
        offers = [o for o in (plan.outbound, plan.return_flight, plan.hotel) if o]
        currencies = sorted({o.currency for o in offers})
        if len(currencies) > 1:
            raise BookingError(f"These offers are in different currencies ({', '.join(currencies)}); a trip uses one. Search again and pick offers in one currency.")

        results = [check_flight(f) for f in (plan.outbound, plan.return_flight) if f]
        results += [check_hotel(plan.hotel)] if plan.hotel else []
        total = sum(map(price, offers))
        # A pending proposal of the same trip is replaced, so the user can never book it twice.
        same = [p.id for p in map(_proposal, self._store.pending_proposals(user_id)) if p.kind == "trip" and _offer_ids(p.plan) == ids]
        return self._propose(
            user_id, "trip", plan, total, currencies[0], results, business_reason, until=_bookable_until(plan), replaces=same
        )

    def propose_trip_update(
        self,
        user_id: str,
        trip_id: int,
        outbound_offer_id: str | None = None,
        return_flight_offer_id: str | None = None,
        hotel_offer_id: str | None = None,
        business_reason: str | None = None,
    ) -> ProposeOutcome:
        """Check the new offers fit the trip and the policy, and save one pending update that adds each, or replaces the trip's own. Changes nothing.

        Every rule is checked on the trip as it will be, with all the new offers in it: a later outbound fits when
        the later hotel it needs is in the same call, so a dependent change is one proposal and one confirm.
        There is no update that removes an item: that needs a partial refund, so only the whole trip can be cancelled.
        """
        ids = {"outbound": outbound_offer_id, "return": return_flight_offer_id, "hotel": hotel_offer_id}
        if not any(ids.values()):
            raise BookingError("Give at least one offer id (an outbound flight, a return flight or a hotel). Search first and use an id from the results.")
        trip = self._active_trip(user_id, trip_id)
        new = {item: self._seen(user_id, offer_id, HotelOffer if item == "hotel" else FlightOffer) for item, offer_id in ids.items() if offer_id}
        plan = trip.plan.model_copy(update={FIELD[item]: offer for item, offer in new.items()})
        changes = [TripChange(item=item, previous=getattr(trip.plan, FIELD[item])) for item in new]
        for change in changes:
            offer = new[change.item]
            if change.item == "hotel":
                check_new_hotel(trip, plan, change.previous, offer, self._now())
            else:
                check_new_flight(trip, plan, change.item, change.previous, offer, self._now())
            noun = "hotel" if change.item == "hotel" else "flight"
            if offer.currency != trip.currency:
                raise BookingError(f"The new {noun} is in {offer.currency}, but trip {trip_id} is in {trip.currency}. Search again and pick a {noun} in {trip.currency}.")
        # Not check_trip: its "already departed" and "check-in in the past" rules would block changing the return mid-trip.
        check_order(plan, lambda *clashing: update_advice(trip, new, clashing))
        olds = [change.previous for change in changes if change.previous]
        # An older pending update of this trip is replaced, so the user never has two cards that both say Confirm.
        older = [p.id for p in map(_proposal, self._store.pending_proposals(user_id)) if p.kind == "flight_change" and p.trip_id == trip.id]
        return self._propose(
            user_id, "flight_change", plan,
            trip.total_cents - sum(map(price, olds)) + sum(map(price, new.values())), trip.currency,
            [check_hotel(offer) if item == "hotel" else check_flight(offer) for item, offer in new.items()], business_reason,
            until=min(map(_until, [*olds, *new.values()])), trip_id=trip.id, changes=changes, replaces=older,
        )

    def propose_trip_cancellation(self, user_id: str, trip_id: int) -> ProposeOutcome:
        """Save a pending cancellation of the whole trip. Cancels nothing."""
        trip = self._active_trip(user_id, trip_id)
        if _starts(trip.plan) <= self._now():
            raise BookingError(f"Trip {trip_id} already started, so it cannot be cancelled. Tell the user.")
        return self._propose(
            user_id, "trip_cancellation", trip.plan, trip.total_cents, trip.currency, [], None, until=_starts(trip.plan), trip_id=trip.id
        )

    def confirm(self, user_id: str, proposal_id: str) -> ConfirmOutcome:
        """Apply the proposal's snapshot, once. Never calls a model or a provider."""
        row = self._store.proposal(user_id, proposal_id)
        if row is None:
            return ConfirmOutcome("not_found", NOT_FOUND)
        proposal = _proposal(row)
        now = _iso(self._now())
        if proposal.kind == "trip":
            trip_id = self._store.confirm(
                user_id, proposal_id, now=now,
                trip={
                    "status": "sent_for_review" if proposal.requires_review else "booked",
                    "plan_json": row["plan_json"],  # the snapshot, as stored
                    "total_cents": proposal.total_cents,
                    "currency": proposal.currency,
                    "confirmation_code": _confirmation_code(),
                },
                expenses=[
                    {"description": description, "amount_cents": amount, "currency": proposal.currency}
                    for description, amount in items(proposal.plan)
                ],
            )
        else:
            # Read before the transaction: had the trip changed since, this proposal would no longer be pending.
            trip = _trip(self._store.trip(user_id, proposal.trip_id))
            if proposal.kind == "trip_cancellation":
                status, lines = "cancelled", [("Refund: trip cancelled", difference(proposal))]
            else:
                # From the whole trip as it will be, not only the new items: replacing the one item over the cap ends the review.
                plan = proposal.plan
                over = [check_flight(f).level for f in (plan.outbound, plan.return_flight) if f] + ([check_hotel(plan.hotel).level] if plan.hotel else [])
                status = "sent_for_review" if proposal.requires_review or any(level != "ok" for level in over) else "booked"
                # One expense line per item it changes, so each reads as today's single change does.
                lines = [(update_expense(proposal.plan, c), change_difference(proposal.plan, c)) for c in proposal.changes]
            applied = self._store.apply(
                user_id, proposal_id, now, trip.id,
                trip={"status": status, "plan_json": row["plan_json"], "total_cents": proposal.total_cents},
                expenses=[{"description": d, "amount_cents": amount, "currency": proposal.currency} for d, amount in lines if amount],
            )
            trip_id = trip.id if applied else None
        if trip_id is not None:
            trip = _trip(self._store.trip(user_id, trip_id))
            return ConfirmOutcome("confirmed", done(proposal, trip), trip)
        # Nothing was confirmed: see what happened to it first (another confirm, a cancel, or the clock).
        proposal = _proposal(self._store.proposal(user_id, proposal_id))
        if proposal.status == "confirmed":
            trip = _trip(self._store.trip(user_id, proposal.trip_id))
            return ConfirmOutcome(
                "already_confirmed", f"This {noun(proposal)} is already confirmed (confirmation {trip.confirmation_code}).", trip
            )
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
            "proposal_kind": proposal.kind,
            "variant": variant(proposal),
            "trip_id": proposal.trip_id,
            "difference_cents": difference(proposal),
            # A trip update: each item it sets, and the offer it replaces (None: it adds the item). Empty for any other proposal.
            "changes": [change.model_dump(mode="json") for change in proposal.changes],
            "title": trip_title(proposal.plan),
            "dates": trip_dates(proposal.plan),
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
                f"- Trip {t.id}: {describe(t.plan)}. Status: {_TRIP_STATUS[t.status]}. "
                f"Total {euros(t.total_cents)}. Confirmation {t.confirmation_code}."
                for t in trips
            ]
        if pending:
            lines.append("Pending proposals (nothing is booked, changed or cancelled until the user confirms):")
            lines += [
                f"- Proposal {p.id}: {pending_line(p)}, expires {p.expires_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC."
                for p in pending
            ]
        return "\n".join(lines)

    def trips(self, user_id: str) -> list[dict]:
        """This user's trips, newest first, each with the offers it booked (the stored snapshot)."""
        return [
            {
                **trip.model_dump(mode="json", exclude={"user_id", "plan"}), **trip.plan.model_dump(mode="json"),
                "title": trip_title(trip.plan), "dates": trip_dates(trip.plan),
            }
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

    def booked_offer_ids(self, user_id: str) -> set[str]:
        """The ids of the offers on this user's trips that are not cancelled, so a search can mark what they already have."""
        return {
            offer.id for trip in map(_trip, self._store.trips(user_id)) if trip.status != "cancelled"
            for offer in (trip.plan.outbound, trip.plan.return_flight, trip.plan.hotel) if offer
        }

    def newest_pending(self, user_id: str) -> str | None:
        """The id of this user's newest proposal still pending in the table, or None."""
        rows = self._store.pending_proposals(user_id)
        return rows[0]["id"] if rows else None

    def _active_trip(self, user_id: str, trip_id: int) -> Trip:
        """This user's trip, not cancelled. Another user's trip id is exactly like one that does not exist."""
        row = self._store.trip(user_id, trip_id)
        if row is None:
            raise BookingError(f"There is no trip {trip_id}. Use a trip id from the current state or from get_my_trips.")
        trip = _trip(row)
        if trip.status == "cancelled":
            raise BookingError(f"Trip {trip_id} is cancelled, so it cannot be changed or cancelled again. Tell the user.")
        return trip

    def _propose(
        self,
        user_id: str,
        kind: Literal["trip", "flight_change", "trip_cancellation"],
        plan: TripPlan,
        total_cents: int,
        currency: str,
        results: list[PolicyResult],
        business_reason: str | None,
        until: datetime,
        trip_id: int | None = None,
        changes: Sequence[TripChange] = (),
        replaces: Sequence[str] = (),
    ) -> ProposeOutcome:
        """Apply the policy results, then save a pending proposal. A hard violation, or a soft one without a reason, saves nothing.

        The proposal expires after PROPOSAL_TTL or at `until` (when what it books departs), whichever is first.
        Saving it cancels this user's pending proposals in `replaces`.
        """
        violations = [r for r in results if r.level != "ok"]
        if any(v.level == "hard" for v in violations):
            return ProposeOutcome("blocked", violations)
        reason = (business_reason or "").strip() or None
        if violations and reason is None:
            return ProposeOutcome("needs_reason", violations)

        now = self._now()
        proposal = Proposal(
            id=secrets.token_urlsafe(16), user_id=user_id, kind=kind, status="pending", plan=plan,
            total_cents=total_cents, currency=currency, requires_review=bool(violations),
            business_reason=reason if violations else None, violations=violations,
            created_at=now, expires_at=min(now + PROPOSAL_TTL, until), decided_at=None, trip_id=trip_id, changes=list(changes),
        )
        self._store.add_proposal({
            **proposal.model_dump(include={"id", "user_id", "kind", "status", "total_cents", "currency", "business_reason", "trip_id"}),
            "plan_json": plan.model_dump_json(),
            "requires_review": int(proposal.requires_review),
            "violations_json": json.dumps([v.model_dump() for v in violations]),
            "created_at": _iso(proposal.created_at),
            "expires_at": _iso(proposal.expires_at),
            "change_json": json.dumps([change.model_dump(mode="json") for change in changes]) if changes else None,
        }, replaces)
        return ProposeOutcome("proposed", violations, proposal)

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
