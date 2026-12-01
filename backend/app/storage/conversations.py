"""Conversation history, per conversation key. SQL only; no model, no channel.

Two tables, because what the model is shown and what the user is shown differ:
- turns: what the model is shown. One row per successful turn, in the model
  library's message format. `context` reads it, starting after the last
  "new conversation", and at most the last CONTEXT_TURNS turns.
- messages: what the user is shown. One row per message on screen, including a
  failed turn's message and its apology. `history` reads it in pages, starting
  after the last "new conversation".

A "new conversation" moves both starts forward and deletes nothing.

Every query filters by conversation_key. That filter is what keeps one user's
conversation invisible to another.
"""

import json
import sqlite3
from dataclasses import dataclass

from pydantic_ai import ModelMessagesTypeAdapter
from pydantic_ai.messages import ModelMessage

CONTEXT_TURNS = 20  # the most turns the model is shown; a row is one whole turn, so a tool call always comes with its result


@dataclass(frozen=True)
class DisplayMessage:
    id: int
    role: str  # "user" or "assistant"
    text: str
    status: str  # "ok" or "error"
    created_at: str
    cards: list[dict]  # the cards shown under the message, in order; empty for most messages


class Conversations:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add_message(self, key: str, role: str, text: str, status: str = "ok") -> DisplayMessage:
        """Save one message to show the user. Returns it as saved."""
        with self._conn:
            message_id = self._insert_message(key, role, text, status)
        return self.history(key, limit=1, before=message_id + 1)[0]  # the newest message up to and including it

    def save_turn(self, key: str, model_messages: list[ModelMessage], reply: str, cards: list[dict]) -> None:
        """Save a finished turn: what the model said and did, and the reply and its cards to show.

        Both rows are written in one transaction, so either both are kept or neither is.
        """
        payload = ModelMessagesTypeAdapter.dump_json(model_messages).decode()
        card_json = json.dumps(cards) if cards else None
        with self._conn:  # one transaction
            self._conn.execute("INSERT INTO turns (conversation_key, messages_json) VALUES (?, ?)", (key, payload))
            self._insert_message(key, "assistant", reply, "ok", card_json)

    def history(self, key: str, limit: int = 30, before: int | None = None) -> list[DisplayMessage]:
        """The newest `limit` messages shown in this conversation since the last "new conversation", oldest first.

        `before` is a message id: pass the oldest id of one page to get the page before it.
        """
        rows = self._conn.execute(
            """
            SELECT id, role, text, status, created_at, card_json FROM messages
            WHERE conversation_key = ? AND (? IS NULL OR id < ?)
              AND id > COALESCE((SELECT after_message_id FROM history_starts WHERE conversation_key = ?), 0)
            ORDER BY id DESC LIMIT ?
            """,
            (key, before, before, key, limit),
        ).fetchall()
        return [_display(r) for r in reversed(rows)]

    def message_with_proposal(self, key: str, proposal_id: str) -> DisplayMessage | None:
        """The message in this conversation whose cards include this trip proposal, or None.

        Found even from before a "new conversation", so an old proposal's buttons still work.
        """
        row = self._conn.execute(
            """
            SELECT id, role, text, status, created_at, card_json FROM messages
            WHERE conversation_key = ? AND card_json IS NOT NULL
              AND EXISTS (SELECT 1 FROM json_each(card_json) WHERE json_extract(value, '$.proposal_id') = ?)
            ORDER BY id DESC LIMIT 1
            """,
            (key, proposal_id),
        ).fetchone()
        return _display(row) if row else None

    def context(self, key: str) -> list[ModelMessage]:
        """What the model should be shown: the turns since the last "new conversation", at most the last CONTEXT_TURNS."""
        row = self._conn.execute(
            "SELECT after_turn_id FROM context_starts WHERE conversation_key = ?", (key,)
        ).fetchone()
        return self._load(key, after_turn_id=row["after_turn_id"] if row else 0)

    def start_new_context(self, key: str) -> None:
        """Start afresh: the model forgets what was said so far, and the user is shown only what comes next."""
        with self._conn:  # one transaction
            self._conn.execute(
                """
                INSERT INTO context_starts (conversation_key, after_turn_id)
                VALUES (?, (SELECT COALESCE(MAX(id), 0) FROM turns WHERE conversation_key = ?))
                ON CONFLICT (conversation_key) DO UPDATE SET after_turn_id = excluded.after_turn_id
                """,
                (key, key),
            )
            self._conn.execute(
                """
                INSERT INTO history_starts (conversation_key, after_message_id)
                VALUES (?, (SELECT COALESCE(MAX(id), 0) FROM messages WHERE conversation_key = ?))
                ON CONFLICT (conversation_key) DO UPDATE SET after_message_id = excluded.after_message_id
                """,
                (key, key),
            )

    def _load(self, key: str, after_turn_id: int) -> list[ModelMessage]:
        # shortcut: older turns are dropped, not summarised; summarise them once conversations need what was said long ago.
        rows = self._conn.execute(
            """
            SELECT messages_json FROM (
                SELECT id, messages_json FROM turns WHERE conversation_key = ? AND id > ? ORDER BY id DESC LIMIT ?
            ) ORDER BY id
            """,
            (key, after_turn_id, CONTEXT_TURNS),
        ).fetchall()
        return [message for row in rows for message in ModelMessagesTypeAdapter.validate_json(row["messages_json"])]

    def _insert_message(self, key: str, role: str, text: str, status: str, card_json: str | None = None) -> int:
        return self._conn.execute(
            "INSERT INTO messages (conversation_key, role, text, status, card_json) VALUES (?, ?, ?, ?, ?)",
            (key, role, text, status, card_json),
        ).lastrowid


def _display(row: sqlite3.Row) -> DisplayMessage:
    return DisplayMessage(
        id=row["id"],
        role=row["role"],
        text=row["text"],
        status=row["status"],
        created_at=row["created_at"],
        cards=json.loads(row["card_json"]) if row["card_json"] else [],
    )
