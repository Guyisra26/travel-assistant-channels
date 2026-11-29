"""The user decided: confirm or cancel a proposal. Plain code, reached by a button or a typed command, never by the model.

Every channel (web, Slack, terminal) comes here, so each behaves the same: the
first confirm or cancel that succeeds saves one assistant message with the
outcome sentence to the conversation shown later; a repeat saves nothing.
"""

from dataclasses import dataclass
from typing import Literal

from app.services.booking import Booking, CancelOutcome, ConfirmOutcome
from app.storage.conversations import Conversations, DisplayMessage


@dataclass(frozen=True)
class Decision:
    outcome: ConfirmOutcome | CancelOutcome
    card: dict | None  # the proposal as it is now; None when this user has no such proposal
    message: DisplayMessage | None  # the message this call saved; None unless it was the first success


def decide(
    booking: Booking, conversations: Conversations, key: str, proposal_id: str, action: Literal["confirm", "cancel"]
) -> Decision:
    """Confirm or cancel this user's proposal. `key` is the conversation key, which is also the user id."""
    outcome = booking.confirm(key, proposal_id) if action == "confirm" else booking.cancel(key, proposal_id)
    first = outcome.status in {"confirmed", "cancelled"}  # not "already_…", "not_pending" or "not_found"
    message = conversations.add_message(key, "assistant", outcome.message) if first else None
    return Decision(outcome, booking.card(key, proposal_id), message)
