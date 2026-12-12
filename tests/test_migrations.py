import sqlite3

from app.db import connect, init_world_state


def test_connect_migrates_pre_m2_schema(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT NOT NULL, parent_id INTEGER, description TEXT DEFAULT '');
        CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT DEFAULT '',
            personality TEXT DEFAULT '', current_location_id INTEGER);
        CREATE TABLE sessions (id INTEGER PRIMARY KEY, character_id INTEGER NOT NULL, created_at TEXT);
        CREATE TABLE events (id INTEGER PRIMARY KEY, timestamp_world TEXT NOT NULL, time_end TEXT, kind TEXT NOT NULL,
            character_ids TEXT DEFAULT '', location_id INTEGER, summary TEXT NOT NULL, superseded_by INTEGER);
        INSERT INTO characters (name) VALUES ('Mira');
        INSERT INTO events (timestamp_world, kind, summary) VALUES ('2087-03-16T08:00', 'skip', 'ancien événement');
        """
    )
    old.commit()
    old.close()

    conn = connect(path)
    event_columns = {row[1] for row in conn.execute("PRAGMA table_info(events)")}
    assert {"source_message_start", "source_message_end", "model", "prompt_version"} <= event_columns
    session_columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    assert "last_extracted_id" in session_columns
    assert conn.execute("SELECT summary FROM events").fetchone()["summary"] == "ancien événement"

    init_world_state(conn, "2087-03-16T08:00")
    assert conn.execute("SELECT COUNT(*) AS n FROM characters").fetchone()["n"] == 1
