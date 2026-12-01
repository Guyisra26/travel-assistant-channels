"""Talk to the agent in a terminal:  uv run python -m app.chat --user dana

The simplest channel. Like every channel it does two things only: decide the
conversation key ("terminal:<user>") and print the reply. The history is in the
database, so quitting and starting again continues the same conversation.

Commands:  new  = start a new conversation (the model forgets)    exit = quit
           confirm / cancel = apply or drop your newest pending proposal (no model involved)
"""

import argparse
import asyncio
import os
import sys

from dotenv import load_dotenv

from app.assistant import decisions
from app.assistant.runner import CardReady, ToolCalled
from app.bootstrap import build
from app.channels.slack_blocks import money
from app.config import load_settings
from app.domain.policy import euros
from app.services.booking import Booking
from app.storage.conversations import Conversations

NO_PENDING = "There is no pending proposal."


def print_event(event: ToolCalled | CardReady) -> None:
    """Show each tool call, and a proposal, trips or expenses as one line. Search cards are not shown: the reply's text says it all."""
    if isinstance(event, ToolCalled):
        rendered = ", ".join(f"{key}={value!r}" for key, value in event.args.items())
        print(f"      [tool] {event.name}({rendered})")
        return
    card = event.card
    if card["kind"] == "trip_proposal":
        kind, variant, policy = card["proposal_kind"], card["variant"], card["policy"]["level"]
        if kind == "flight_change":
            difference = card["difference_cents"]
            what = " and ".join(
                f"{'change' if c['previous'] else 'add'} the {c['item']}{'' if c['item'] == 'hotel' else ' flight'}" for c in card["changes"]
            )
            verb = "update" if variant == "trip_update" else "add" if variant.startswith("add_") else "change"
            print(
                f"      [proposal] {what}, new total {euros(card['total_cents'])} "
                f"({'fare' if variant == 'flight_change' else 'price'} difference {'+' if difference > 0 else ''}{euros(difference)}), "
                f"policy {policy}: type confirm to {verb}"
            )
        elif kind == "trip_cancellation":
            print(f"      [proposal] cancel trip {card['confirmation_code']}, refund {euros(card['total_cents'])}: type confirm to cancel")
        else:
            print(f"      [proposal] total {euros(card['total_cents'])}, policy {policy}: type confirm to book")
    elif card["kind"] == "trips":
        trips = "; ".join(
            f"{t['confirmation_code']} {t['status'].replace('_', ' ')} {money(t['total_cents'], t['currency'])}" for t in card["trips"]
        )
        print(f"      [trips] {trips}")
    elif card["kind"] == "expenses":
        total = f"total {money(card['total_cents'], card['currency'])}" if card["currency"] else "in more than one currency"
        print(f"      [expenses] {len(card['expenses'])} expenses, {total}")


def decide(booking: Booking, conversations: Conversations, key: str, command: str) -> str:
    """Confirm or cancel this user's newest pending proposal. Returns the sentence to print."""
    proposal_id = booking.newest_pending(key)
    if proposal_id is None:
        return NO_PENDING
    return decisions.decide(booking, conversations, key, proposal_id, command).outcome.message


async def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Talk to the travel assistant in a terminal.")
    parser.add_argument("--user", default="me", help="who is talking; each user has their own conversation")
    args = parser.parse_args()

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set. Copy .env.example to backend/.env and put your key there.")
        return 1

    wired = build(load_settings())
    runner, conversations = wired.runner, wired.conversations
    key = f"terminal:{args.user}"
    print(f'Travel assistant, talking as "{args.user}". Type "new" for a new conversation, "exit" to quit.')
    earlier = conversations.history(key, limit=6)
    if earlier:
        print("      (earlier in this conversation)")
        for message in earlier:
            print(f"{'You' if message.role == 'user' else 'Ava'}:  {message.text}")
        print()
    while True:
        try:
            text = input("You:  ").strip()
        except EOFError:
            break
        if text.lower() in {"exit", "quit"}:
            break
        if text.lower() == "new":
            runner.start_new_conversation(key)
            print("      (new conversation)\n")
            continue
        if text.lower() in {"confirm", "cancel"}:
            print(f"Ava:  {decide(wired.booking, conversations, key, text.lower())}\n")
            continue
        if not text:
            continue
        reply = await runner.run_turn(key, text, print_event)
        print(f"Ava:  {reply.text}\n")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
