-- One row per turn (the user's message and everything the agent did to answer it).
-- conversation_key is "slack:<user id>", "web:<issued id>" or "terminal:<name>".
CREATE TABLE IF NOT EXISTS turns (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_key TEXT    NOT NULL,
    messages_json    TEXT    NOT NULL,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS turns_by_conversation ON turns (conversation_key, id);

-- Where the model's context starts for each conversation. "New conversation"
-- moves this marker forward; it never deletes a turn.
CREATE TABLE IF NOT EXISTS context_starts (
    conversation_key TEXT    PRIMARY KEY,
    after_turn_id    INTEGER NOT NULL
);
