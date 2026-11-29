"""The web channel: the HTTP API the React chat calls.

Like every channel it does two things only: decide the conversation key and
show the reply. The key is "web:<uid>", where uid comes from a cookie this
server issues. It never comes from the request body, so a browser can only
ever reach its own conversation.

A trip proposal is confirmed or cancelled by its own endpoint, by code alone:
no model is called. The proposal must be this browser's; anyone else's id is
answered exactly like an unknown one (404).

The chat endpoint speaks AG-UI, the event protocol the React client reads. The
turn itself is run by Runner.run_turn, like in every channel; this module only
translates what the runner reports (tool calls, the cards their results make,
then the reply) into AG-UI events. A card is a CUSTOM event named "card"; the
same card is on the assistant message that /api/history returns.

Every handler is `async def`, so all database access happens on the event
loop's one thread and never interleaves with a running turn's writes.
"""

import asyncio
import json
import logging
import secrets
import uuid
from dataclasses import asdict
from typing import Annotated

from ag_ui.core import (
    BaseEvent,
    CustomEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.assistant.cards import refresh
from app.assistant.runner import APOLOGY, CardReady, Reply, Runner, ToolCalled
from app.config import Settings
from app.services.booking import Booking
from app.storage.conversations import Conversations

log = logging.getLogger(__name__)

MAX_TEXT_CHARS = 4000
COOKIE_NAME = "uid"
COOKIE_MAX_AGE = 365 * 24 * 60 * 60  # one year, in seconds


def create_app(runner: Runner, conversations: Conversations, booking: Booking, settings: Settings) -> FastAPI:
    app = FastAPI()
    # Turns still running. Holding each task here until it is done means a turn
    # finishes and is saved even after its browser has gone away.
    running: set[asyncio.Task] = set()

    @app.middleware("http")
    async def identify(request: Request, call_next):
        """Give each browser a random id the first time it calls, and remember it in a cookie."""
        if request.url.path == "/slack/events":  # Slack's servers, not a browser: no id, no cookie
            return await call_next(request)
        uid = request.cookies.get(COOKIE_NAME)
        is_new = not uid
        if is_new:
            uid = secrets.token_urlsafe(32)
        request.state.uid = uid
        response = await call_next(request)
        if is_new:
            response.set_cookie(
                COOKIE_NAME,
                uid,
                max_age=COOKIE_MAX_AGE,
                path="/",
                httponly=True,  # page scripts cannot read it
                samesite="lax",  # other sites cannot post to us with it
                secure=settings.cookie_secure,
            )
        return response

    @app.get("/api/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/history")
    async def history(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        before: Annotated[int | None, Query(ge=1)] = None,
    ) -> dict:
        """One page of what this browser's conversation showed, oldest first. A proposal card shows its status now."""
        key = _key(request)
        # Ask for one row more than the page holds: if it comes back, there is an older page.
        messages = conversations.history(key, limit=limit + 1, before=before)
        has_more = len(messages) > limit
        if has_more:
            messages = messages[1:]  # oldest first, so the extra row is the first one
        return {
            "messages": [{**asdict(m), "cards": refresh(m.cards, booking, key)} for m in messages],
            "has_more": has_more,
        }

    @app.post("/api/proposals/{proposal_id}/confirm")
    async def confirm(request: Request, proposal_id: str) -> JSONResponse:
        """Book this browser's proposal. Confirming again changes nothing and returns the same card."""
        key = _key(request)
        outcome = booking.confirm(key, proposal_id)
        return _decided(key, proposal_id, outcome.status, outcome.message, first_time=outcome.status == "confirmed")

    @app.post("/api/proposals/{proposal_id}/cancel")
    async def cancel(request: Request, proposal_id: str) -> JSONResponse:
        """Cancel this browser's pending proposal. Cancelling again changes nothing."""
        key = _key(request)
        outcome = booking.cancel(key, proposal_id)
        return _decided(key, proposal_id, outcome.status, outcome.message, first_time=outcome.status == "cancelled")

    def _decided(key: str, proposal_id: str, status: str, message: str, first_time: bool) -> JSONResponse:
        """The response to a confirm or cancel. Only the first one saves a message to the conversation."""
        if status == "not_found":
            raise HTTPException(404, detail=message)
        card = booking.card(key, proposal_id)
        if status == "not_pending":
            return JSONResponse({"detail": message, "card": card}, status_code=409)
        saved = conversations.add_message(key, "assistant", message) if first_time else None
        return JSONResponse({"card": card, "message": asdict(saved) if saved else None})

    @app.post("/api/conversation/new", status_code=204)
    async def new_conversation(request: Request) -> Response:
        """The model forgets this conversation so far. The history shown stays."""
        runner.start_new_conversation(_key(request))
        return Response(status_code=204)

    @app.post("/api/chat")
    async def chat(request: Request, run: RunAgentInput) -> StreamingResponse:
        """Answer the browser's newest message, as a stream of AG-UI events."""
        text = _new_text(run)  # rejects a bad message before anything is saved
        key = _key(request)
        queue: asyncio.Queue[BaseEvent | None] = asyncio.Queue()
        queue.put_nowait(RunStartedEvent(thread_id=run.thread_id, run_id=run.run_id))

        def on_event(event: ToolCalled | CardReady) -> None:
            if isinstance(event, ToolCalled):
                queue.put_nowait(ToolCallStartEvent(tool_call_id=event.id, tool_call_name=event.name))
                queue.put_nowait(ToolCallArgsEvent(tool_call_id=event.id, delta=json.dumps(event.args)))
                queue.put_nowait(ToolCallEndEvent(tool_call_id=event.id))
            elif isinstance(event, CardReady):
                queue.put_nowait(CustomEvent(name="card", value=event.card))

        async def turn() -> None:
            try:
                reply = await runner.run_turn(key, text, on_event)
                for event in _closing_events(run, reply):
                    queue.put_nowait(event)
            except Exception:  # noqa: BLE001 - the browser must always learn that the turn is over
                log.exception("turn_crashed conversation=%s", key)
                queue.put_nowait(RunErrorEvent(message=APOLOGY))
            finally:
                queue.put_nowait(None)  # tells the stream the turn is over

        # The turn runs as its own task, not inside the response: if the browser
        # disconnects, the response stops but the turn still finishes and is saved.
        task = asyncio.create_task(turn())
        running.add(task)
        task.add_done_callback(running.discard)

        encoder = EventEncoder()

        async def stream():
            # Each event is sent as soon as the turn produces it, not at the end.
            while (event := await queue.get()) is not None:
                yield encoder.encode(event)

        return StreamingResponse(stream(), media_type=encoder.get_content_type())

    return app


def _key(request: Request) -> str:
    """The conversation key, from the id the cookie carries."""
    return f"web:{request.state.uid}"


def _new_text(run: RunAgentInput) -> str:
    """The browser's newest message: the last message, if it is the user's.

    Everything else in the body (earlier messages, threadId, state, tools) is
    ignored. The conversation so far is what this server saved, not what the
    browser says it was.
    """
    last = run.messages[-1] if run.messages else None
    if last is None or last.role != "user" or not isinstance(last.content, str):
        raise HTTPException(400, detail="The last message must be a text message from the user.")
    text = last.content.strip()
    if not text:
        raise HTTPException(400, detail="The message is empty.")
    if len(text) > MAX_TEXT_CHARS:
        raise HTTPException(400, detail=f"The message is longer than {MAX_TEXT_CHARS} characters.")
    return text


def _closing_events(run: RunAgentInput, reply: Reply) -> list[BaseEvent]:
    """How the stream ends: the reply as one text message, or the apology as a run error."""
    if not reply.ok:
        return [RunErrorEvent(message=reply.text)]
    message_id = str(uuid.uuid4())
    return [
        TextMessageStartEvent(message_id=message_id, role="assistant"),
        TextMessageContentEvent(message_id=message_id, delta=reply.text),
        TextMessageEndEvent(message_id=message_id),
        RunFinishedEvent(thread_id=run.thread_id, run_id=run.run_id),
    ]
