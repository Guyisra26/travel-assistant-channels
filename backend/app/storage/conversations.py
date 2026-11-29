"""Conversation history, per conversation key. SQL only; no model, no channel.

Two views of the same rows:
- transcript: everything ever said, for showing to the user.
- context: what is sent to the model, which starts after the last "new conversation".

Every query filters by conversation_key. That filter is what keeps one user's
conversation invisible to another.
"""

import sqlite3

from pydantic_ai import ModelMessagesTypeAdapter
from pydantic_ai.messages import ModelMessage


class Conversations:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def append(self, key: str, messages: list[ModelMessage]) -> None:
        """Save one turn's messages."""
        payload = ModelMessagesTypeAdapter.dump_json(messages).decode()
        with self._conn:  # one transaction
            self._conn.execute("INSERT INTO turns (conversation_key, messages_json) VALUES (?, ?)", (key, payload))

    def transcript(self, key: str) -> list[ModelMessage]:
        """Everything ever said in this conversation."""
        return self._load(key, after_turn_id=0)

    def context(self, key: str) -> list[ModelMessage]:
        """What the model should be shown: the turns since the last "new conversation"."""
        row = self._conn.execute(
            "SELECT after_turn_id FROM context_starts WHERE conversation_key = ?", (key,)
        ).fetchone()
        return self._load(key, after_turn_id=row["after_turn_id"] if row else 0)

    def start_new_context(self, key: str) -> None:
        """Make the model forget what was said so far. The transcript is kept."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO context_starts (conversation_key, after_turn_id)
                VALUES (?, (SELECT COALESCE(MAX(id), 0) FROM turns WHERE conversation_key = ?))
                ON CONFLICT (conversation_key) DO UPDATE SET after_turn_id = excluded.after_turn_id
                """,
                (key, key),
            )

    def _load(self, key: str, after_turn_id: int) -> list[ModelMessage]:
        rows = self._conn.execute(
            "SELECT messages_json FROM turns WHERE conversation_key = ? AND id > ? ORDER BY id",
            (key, after_turn_id),
        ).fetchall()
        return [message for row in rows for message in ModelMessagesTypeAdapter.validate_json(row["messages_json"])]
