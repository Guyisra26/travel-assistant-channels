"""Open the SQLite database and make sure its tables exist."""

import sqlite3
from pathlib import Path

_SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (and create if needed) the database file at `path`."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: the web server may use the connection from worker threads.
    # The default transaction mode, on purpose: storage/bookings.py opens its own BEGIN IMMEDIATE, which autocommit=True would change.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")  # readers do not block the writer
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA)
    conn.commit()
    return conn
