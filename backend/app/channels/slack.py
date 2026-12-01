"""The Slack channel: a direct message with the bot.

Like every channel it does two things only: decide the conversation key and
show the reply. The turn itself is run by Runner.run_turn, as in every channel.

A DM with the bot is one continuous conversation per Slack user, until they
write "new conversation". The key is "slack:<team id>:<user id>", taken from
the event Slack signed, never from the message text. The team id is part of it
because a user id is only unique inside one workspace.

How a message travels (Events API over HTTP): Slack POSTs the event to
/slack/events. Bolt checks the request's signature with the signing secret,
answers Slack 200 straight away (Slack wants that within 3 seconds, or it sends
the event again), and only then runs our listener as a background task. So a
turn may take as long as it needs; the user sees "Working on it…" meanwhile.

A click on a proposal's Confirm or Cancel button arrives at the same URL, signed
the same way. The listener acknowledges it first, then books or cancels by code
alone (no model), for the user Slack says clicked, and redraws the message.

A click on a pick's Choose button is acknowledged the same way. The pick is
marked chosen and the message loses its Choose buttons; then the button's
sentence is answered exactly as if the user who clicked had typed it.
"""

import asyncio
import logging
from collections import deque

from fastapi import FastAPI, Request
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
from slack_bolt.async_app import AsyncApp

from app.assistant.cards import refresh
from app.assistant.decisions import decide
from app.assistant.runner import CardReady, Runner, ToolCalled
from app.channels.slack_blocks import CANCEL_ACTION, CONFIRM_ACTION, PICK_ACTION, blocks_for_reply, chosen
from app.channels.web import MAX_TEXT_CHARS
from app.config import Settings
from app.services.booking import Booking
from app.storage.conversations import Conversations

log = logging.getLogger(__name__)

WORKING = "Working on it…"
# The line shown while a tool runs. A tool not listed here shows WORKING.
PROGRESS = {"search_flights": "Searching flights…", "search_hotels": "Searching hotels…"}
NEW_CONVERSATION_COMMANDS = {"new", "new conversation"}
NEW_CONVERSATION_DONE = "Started a new conversation. I no longer remember what we discussed before."
TOO_LONG = f"That message is too long for me. Please send a shorter one (at most {MAX_TEXT_CHARS} characters)."
SEEN_LIMIT = 1000


def _key(team_id: str, user_id: str) -> str:
    """The conversation key of a Slack user: a user id is only unique inside one workspace."""
    return f"slack:{team_id}:{user_id}"


class SlackChannel:
    """Answers one Slack message event or button click. Knows nothing of Bolt, so tests drive it with a fake client.

    `client` is anything with async chat_postMessage, chat_update and
    chat_postEphemeral, as Slack's AsyncWebClient has.
    """

    def __init__(self, runner: Runner, conversations: Conversations, booking: Booking) -> None:
        self._runner = runner
        self._conversations = conversations
        self._booking = booking
        # The messages already answered, newest last; the oldest are forgotten past SEEN_LIMIT.
        # This is memory of this one process: after a restart it is empty, so an
        # event Slack redelivers right across a restart could be answered twice.
        self._seen: deque[str] = deque(maxlen=SEEN_LIMIT)

    async def handle_message(self, event: dict, team_id: str, client) -> None:
        text = (event.get("text") or "").strip()
        # Only a person's own new message in a DM. A bot's message (our own
        # replies included) has bot_id; an edit or a delete has a subtype.
        if event.get("channel_type") != "im" or event.get("bot_id") or event.get("subtype") or not text or not event.get("user"):
            return

        # Slack sends an event again when it did not get a 200 fast enough; answer it once.
        message_id = event.get("client_msg_id") or f"{event['channel']}:{event['ts']}"
        if message_id in self._seen:
            return
        self._seen.append(message_id)  # before any await, so a retry arriving meanwhile is already seen
        await self._answer(_key(team_id, event["user"]), event["channel"], text, client)

    async def handle_choice(self, text: str, team_id: str, user_id: str, channel: str, message: dict, client) -> None:
        """A Choose click on a pick in `message` (as the click's payload carries it). `text` is the button's sentence.

        The user is the one Slack says clicked. The message loses its Choose
        buttons and marks the pick chosen; then `text` is answered as a typed message.
        """
        key = _key(team_id, user_id)
        try:
            await client.chat_update(channel=channel, ts=message["ts"], text=message["text"], blocks=chosen(message["blocks"], text))
        except Exception:  # the old message keeps its buttons; the choice is still answered
            log.exception("slack_choice_mark_failed conversation=%s", key)
        await self._answer(key, channel, text, client)

    async def _answer(self, key: str, channel: str, text: str, client) -> None:
        """Answer `text` from the user of `key` in the DM `channel`: a new conversation, a refusal, or a turn shown as it runs."""
        if text.lower() in NEW_CONVERSATION_COMMANDS:
            self._runner.start_new_conversation(key)
            await client.chat_postMessage(channel=channel, text=NEW_CONVERSATION_DONE)
            return

        if len(text) > MAX_TEXT_CHARS:
            await client.chat_postMessage(channel=channel, text=TOO_LONG)  # nothing is saved
            return

        try:
            placeholder = await client.chat_postMessage(channel=channel, text=WORKING)
            ts = placeholder["ts"]
            progress: list[asyncio.Task] = []

            def on_event(happened: ToolCalled | CardReady) -> None:
                # The runner calls this synchronously, so the Slack call runs as its own task.
                if isinstance(happened, ToolCalled):
                    line = PROGRESS.get(happened.name, WORKING)
                    progress.append(asyncio.create_task(client.chat_update(channel=channel, ts=ts, text=line)))

            reply = await self._runner.run_turn(key, text, on_event)
            # Wait for every progress line first, so a late one can never overwrite
            # the answer. A failed progress line is only cosmetic, so it is not raised.
            await asyncio.gather(*progress, return_exceptions=True)
            try:
                await client.chat_update(channel=channel, ts=ts, text=reply.text, blocks=blocks_for_reply(reply.text, reply.cards))
            except Exception:  # Slack refused the cards; the text alone must still replace "Working on it"
                log.exception("slack_blocks_rejected conversation=%s", key)
                await client.chat_update(channel=channel, ts=ts, text=reply.text)
        except Exception:  # Slack refused a call; whatever the runner saved stays saved
            log.exception("slack_delivery_failed conversation=%s", key)

    async def handle_decision(
        self, action: str, proposal_id: str, team_id: str, user_id: str, channel: str, message_ts: str, client
    ) -> None:
        """A Confirm or Cancel click on the proposal in message `message_ts`. `action` is "confirm" or "cancel".

        The user is the one Slack says clicked; the proposal id is only the
        button's value, so anyone else's id is answered like an unknown one,
        to the clicking user alone.
        """
        key = _key(team_id, user_id)
        try:
            decision = decide(self._booking, self._conversations, key, proposal_id, action)
            if decision.outcome.status == "not_found":
                await client.chat_postEphemeral(channel=channel, user=user_id, text=decision.outcome.message)
                return
            shown = self._conversations.message_with_proposal(key, proposal_id)
            if shown is None:
                await client.chat_postMessage(channel=channel, text=decision.outcome.message)
                return
            # Redrawn from the stored reply, so the card shows the proposal as it is now (and a decided one has no buttons).
            cards = refresh(shown.cards, self._booking, key)
            await client.chat_update(
                channel=channel, ts=message_ts, text=shown.text, blocks=blocks_for_reply(shown.text, cards, choosable=False)
            )
            if decision.message:  # the first success only; a repeated click posts nothing
                await client.chat_postMessage(channel=channel, text=decision.message.text)
        except Exception:  # Slack refused a call; the decision itself is already saved
            log.exception("slack_decision_failed conversation=%s", key)


def mount_slack(app: FastAPI, runner: Runner, conversations: Conversations, booking: Booking, settings: Settings) -> bool:
    """Add POST /slack/events to the app when both Slack settings are present. Returns whether it did.

    Without them nothing is added, so the server still runs, without Slack.
    """
    if not (settings.slack_bot_token and settings.slack_signing_secret):
        return False
    bolt = AsyncApp(token=settings.slack_bot_token, signing_secret=settings.slack_signing_secret)
    channel = SlackChannel(runner, conversations, booking)

    @bolt.event("message")
    async def on_message(event: dict, body: dict, client) -> None:
        # Bolt calls this only for a request whose signature it verified, after it
        # has already answered Slack 200. body["team_id"] is the workspace the event came from.
        await channel.handle_message(event, body["team_id"], client)

    async def on_click(ack, body: dict, action: dict, client) -> None:
        # A block_actions payload Bolt verified. Slack shows the user an error unless it is acknowledged within 3 seconds.
        await ack()
        await channel.handle_decision(
            "confirm" if action["action_id"] == CONFIRM_ACTION else "cancel", action["value"],
            body["team"]["id"], body["user"]["id"], body["container"]["channel_id"], body["container"]["message_ts"], client,
        )

    bolt.action(CONFIRM_ACTION)(on_click)
    bolt.action(CANCEL_ACTION)(on_click)

    @bolt.action(PICK_ACTION)
    async def on_choose(ack, body: dict, action: dict, client) -> None:
        await ack()  # within 3 seconds, as on_click; the turn runs after
        await channel.handle_choice(
            action["value"], body["team"]["id"], body["user"]["id"], body["container"]["channel_id"], body["message"], client
        )

    handler = AsyncSlackRequestHandler(bolt)

    @app.post("/slack/events")
    async def slack_events(request: Request):
        return await handler.handle(request)

    return True
