"""Offers seen, proposals, trips and expenses. SQL only; no model, no channel.

Every query filters by user_id. That filter is what keeps one user's proposals
and trips invisible to another: someone else's id finds nothing, exactly like
an id that does not exist.

Values come in and go out as plain columns (JSON as text, times as ISO
strings); turning them into domain objects is the service's job.
"""

import sqlite3
from collections.abc import Sequence

_PROPOSAL_COLUMNS = (
    "id", "user_id", "kind", "status", "plan_json", "total_cents", "currency", "requires_review",
    "business_reason", "violations_json", "created_at", "expires_at", "trip_id", "change_json",
)


class Bookings:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def remember_offers(self, user_id: str, offers: list[tuple[str, str, str]], now: str) -> None:
        """Save (offer_id, kind, offer_json) as shown to this user; showing an id again replaces it."""
        with self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO offers_seen (user_id, offer_id, kind, offer_json, created_at) VALUES (?, ?, ?, ?, ?)",
                [(user_id, offer_id, kind, offer_json, now) for offer_id, kind, offer_json in offers],
            )

    def offer(self, user_id: str, offer_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT kind, offer_json FROM offers_seen WHERE user_id = ? AND offer_id = ?", (user_id, offer_id)
        ).fetchone()

    def add_proposal(self, row: dict, replaces: Sequence[str]) -> None:
        """Save a new pending proposal and cancel this user's pending proposals in `replaces`, in one transaction.

        `row` has a value for each of _PROPOSAL_COLUMNS.
        """
        with self._conn:
            self._conn.executemany(
                "UPDATE proposals SET status = 'cancelled', decided_at = ? WHERE id = ? AND user_id = ? AND status = 'pending'",
                [(row["created_at"], proposal_id, row["user_id"]) for proposal_id in replaces],
            )
            self._conn.execute(
                f"INSERT INTO proposals ({', '.join(_PROPOSAL_COLUMNS)}) VALUES ({', '.join(':' + c for c in _PROPOSAL_COLUMNS)})",
                row,
            )

    def proposal(self, user_id: str, proposal_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM proposals WHERE id = ? AND user_id = ?", (proposal_id, user_id)
        ).fetchone()

    def pending_proposals(self, user_id: str) -> list[sqlite3.Row]:
        """Proposals still pending in the table (expired ones too), newest first."""
        return self._conn.execute(
            "SELECT * FROM proposals WHERE user_id = ? AND status = 'pending' ORDER BY rowid DESC", (user_id,)
        ).fetchall()

    def confirm(self, user_id: str, proposal_id: str, now: str, trip: dict, expenses: list[dict]) -> int | None:
        """Mark the proposal confirmed and record its trip and expenses, all in one transaction.

        Only a proposal that is this user's, pending and not expired at `now` is
        confirmed. Returns the new trip's id, or None when nothing was confirmed
        (then nothing at all was written).
        """
        with self._conn:
            # IMMEDIATE takes the write lock first, so a second confirm (on any connection) waits, then sees this one.
            self._conn.execute("BEGIN IMMEDIATE")
            changed = self._conn.execute(
                """
                UPDATE proposals SET status = 'confirmed', decided_at = ?
                WHERE id = ? AND user_id = ? AND status = 'pending' AND expires_at > ?
                """,
                (now, proposal_id, user_id, now),
            ).rowcount
            if changed != 1:
                return None
            trip_id = self._conn.execute(
                """
                INSERT INTO trips (user_id, status, plan_json, total_cents, currency, confirmation_code, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, trip["status"], trip["plan_json"], trip["total_cents"], trip["currency"], trip["confirmation_code"], now),
            ).lastrowid
            self._conn.executemany(
                "INSERT INTO expenses (user_id, trip_id, description, amount_cents, currency, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [(user_id, trip_id, e["description"], e["amount_cents"], e["currency"], now) for e in expenses],
            )
            self._conn.execute("UPDATE proposals SET trip_id = ? WHERE id = ? AND user_id = ?", (trip_id, proposal_id, user_id))
            return trip_id

    def apply(self, user_id: str, proposal_id: str, now: str, trip_id: int, trip: dict, expense: dict | None) -> bool:
        """Confirm a change or a cancellation of a trip: update the trip and record its expense, in one transaction.

        Like confirm, only a pending, unexpired proposal of this user's is
        applied; otherwise nothing is written and it returns False. Every other
        pending proposal on the same trip is cancelled: it was built on the trip
        as it was, so it must never be confirmed later.
        """
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            changed = self._conn.execute(
                """
                UPDATE proposals SET status = 'confirmed', decided_at = ?
                WHERE id = ? AND user_id = ? AND status = 'pending' AND expires_at > ?
                """,
                (now, proposal_id, user_id, now),
            ).rowcount
            if changed != 1:
                return False
            self._conn.execute(
                "UPDATE trips SET status = ?, plan_json = ?, total_cents = ? WHERE id = ? AND user_id = ?",
                (trip["status"], trip["plan_json"], trip["total_cents"], trip_id, user_id),
            )
            if expense:
                self._conn.execute(
                    "INSERT INTO expenses (user_id, trip_id, description, amount_cents, currency, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, trip_id, expense["description"], expense["amount_cents"], expense["currency"], now),
                )
            self._conn.execute(
                "UPDATE proposals SET status = 'cancelled', decided_at = ? WHERE user_id = ? AND trip_id = ? AND status = 'pending'",
                (now, user_id, trip_id),
            )
            return True

    def cancel(self, user_id: str, proposal_id: str, now: str) -> bool:
        """Cancel this user's proposal if it is pending. Returns whether it did."""
        with self._conn:
            return self._conn.execute(
                "UPDATE proposals SET status = 'cancelled', decided_at = ? WHERE id = ? AND user_id = ? AND status = 'pending'",
                (now, proposal_id, user_id),
            ).rowcount == 1

    def trip(self, user_id: str, trip_id: int) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM trips WHERE id = ? AND user_id = ?", (trip_id, user_id)).fetchone()

    def trips(self, user_id: str) -> list[sqlite3.Row]:
        return self._conn.execute("SELECT * FROM trips WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()

    def expenses(self, user_id: str) -> list[sqlite3.Row]:
        return self._conn.execute("SELECT * FROM expenses WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()
