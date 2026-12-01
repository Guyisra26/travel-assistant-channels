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

-- One row per message shown to the user; the model never reads it.
-- card_json is the cards shown under an assistant message, as a JSON list, or NULL when it has none.
CREATE TABLE IF NOT EXISTS messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_key TEXT    NOT NULL,
    role             TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    text             TEXT    NOT NULL,
    card_json        TEXT,
    status           TEXT    NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'error')),
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages (conversation_key, id);

-- Where the messages shown to the user start for each conversation: after this
-- message id. "New conversation" moves it with context_starts; no message is deleted.
CREATE TABLE IF NOT EXISTS history_starts (
    conversation_key TEXT    PRIMARY KEY,
    after_message_id INTEGER NOT NULL
);

-- Every offer a search showed a user, so a later proposal can snapshot it by id.
-- An id is only usable by the user it was shown to.
CREATE TABLE IF NOT EXISTS offers_seen (
    user_id    TEXT NOT NULL,
    offer_id   TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('flight', 'hotel')),
    offer_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, offer_id)
);

-- What the model proposed; only the user's confirm applies it: a new trip, an
-- update of a trip, or a trip's cancellation. An update (add or replace a flight
-- or the hotel) has the kind 'flight_change': the name from when only a flight
-- could change, kept because the CHECK below cannot change on an existing table.
-- Times are UTC ISO strings of one fixed format, so they compare as text.
-- "Expired" is not a status: it is a pending row past expires_at.
-- trip_id: for a change or a cancellation, the trip it acts on (set when proposed);
-- for a new trip, the trip it booked (set at confirm).
-- change_json: for an update only, a list with one entry per item it sets:
-- [{"item": "outbound"|"return"|"hotel", "previous": <the replaced offer, or null when added>}, ...].
-- Rows saved before an update could set several items hold one such object, not a list; rows saved
-- before hotels and additions hold {"leg": "outbound"|"return", "previous": <the replaced flight offer>}.
CREATE TABLE IF NOT EXISTS proposals (
    id              TEXT    PRIMARY KEY,
    user_id         TEXT    NOT NULL,
    kind            TEXT    NOT NULL CHECK (kind IN ('trip', 'flight_change', 'trip_cancellation')),
    status          TEXT    NOT NULL CHECK (status IN ('pending', 'confirmed', 'cancelled')),
    plan_json       TEXT    NOT NULL,
    total_cents     INTEGER NOT NULL,
    currency        TEXT    NOT NULL,
    requires_review INTEGER NOT NULL CHECK (requires_review IN (0, 1)),
    business_reason TEXT,
    violations_json TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,
    expires_at      TEXT    NOT NULL,
    decided_at      TEXT,
    trip_id         INTEGER REFERENCES trips (id),
    change_json     TEXT
);

CREATE INDEX IF NOT EXISTS proposals_by_user ON proposals (user_id, status);

CREATE TABLE IF NOT EXISTS trips (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           TEXT    NOT NULL,
    status            TEXT    NOT NULL CHECK (status IN ('booked', 'sent_for_review', 'cancelled')),
    plan_json         TEXT    NOT NULL,
    total_cents       INTEGER NOT NULL,
    currency          TEXT    NOT NULL,
    confirmation_code TEXT    NOT NULL,
    created_at        TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS trips_by_user ON trips (user_id, id);

CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      TEXT    NOT NULL,
    trip_id      INTEGER NOT NULL REFERENCES trips (id),
    description  TEXT    NOT NULL,
    amount_cents INTEGER NOT NULL,
    currency     TEXT    NOT NULL,
    created_at   TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS expenses_by_user ON expenses (user_id, id);
