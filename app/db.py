import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    parent_id INTEGER REFERENCES locations(id),
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    personality TEXT NOT NULL DEFAULT '',
    current_location_id INTEGER REFERENCES locations(id),
    home_location_id INTEGER REFERENCES locations(id),
    is_user INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_extracted_id INTEGER NOT NULL DEFAULT 0,
    location_id INTEGER REFERENCES locations(id)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    timestamp_world TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'narrator')),
    content TEXT NOT NULL,
    character_id INTEGER REFERENCES characters(id)
);

CREATE TABLE IF NOT EXISTS session_characters (
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    character_id INTEGER NOT NULL REFERENCES characters(id),
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, character_id)
);

CREATE TABLE IF NOT EXISTS world_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    world_time TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS world_rules (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    content TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id),
    days TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    location_id INTEGER REFERENCES locations(id),
    activity TEXT NOT NULL DEFAULT '',
    CHECK (end_time > start_time)
);

CREATE TABLE IF NOT EXISTS schedule_overrides (
    id INTEGER PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id),
    date_start TEXT NOT NULL,
    date_end TEXT NOT NULL,
    location_id INTEGER REFERENCES locations(id),
    activity TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    CHECK (date_end >= date_start)
);

CREATE TABLE IF NOT EXISTS location_history (
    id INTEGER PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id),
    location_id INTEGER NOT NULL REFERENCES locations(id),
    start_time TEXT NOT NULL,
    end_time TEXT,
    note TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_location_history_open
    ON location_history(character_id, end_time);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    timestamp_world TEXT NOT NULL,
    time_end TEXT,
    kind TEXT NOT NULL,
    character_ids TEXT NOT NULL DEFAULT '',
    location_id INTEGER REFERENCES locations(id),
    summary TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 1,
    superseded_by INTEGER REFERENCES events(id)
);

CREATE INDEX IF NOT EXISTS idx_events_time ON events(timestamp_world);

CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY,
    timestamp_world TEXT NOT NULL,
    time_end TEXT,
    character_ids TEXT NOT NULL,
    location_id INTEGER REFERENCES locations(id),
    summary TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 1,
    source_message_start INTEGER,
    source_message_end INTEGER,
    model TEXT,
    prompt_version INTEGER NOT NULL DEFAULT 1,
    superseded_by INTEGER REFERENCES interactions(id)
);

CREATE INDEX IF NOT EXISTS idx_interactions_time ON interactions(timestamp_world);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY,
    character_id INTEGER REFERENCES characters(id),
    character_ids TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',
    start_time TEXT NOT NULL,
    end_time TEXT,
    location_id INTEGER REFERENCES locations(id),
    importance INTEGER NOT NULL DEFAULT 1,
    superseded_by INTEGER REFERENCES facts(id),
    source_message_start INTEGER,
    source_message_end INTEGER,
    model TEXT,
    prompt_version INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_facts_character ON facts(character_id, end_time);

CREATE INDEX IF NOT EXISTS idx_facts_time ON facts(start_time);

CREATE TABLE IF NOT EXISTS character_traits (
    id INTEGER PRIMARY KEY,
    character_id INTEGER NOT NULL REFERENCES characters(id),
    trait TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT
);

CREATE TABLE IF NOT EXISTS relations (
    id INTEGER PRIMARY KEY,
    character_a INTEGER NOT NULL REFERENCES characters(id),
    character_b INTEGER NOT NULL REFERENCES characters(id),
    status TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT,
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS mutations (
    id INTEGER PRIMARY KEY,
    timestamp_world TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    character_ids TEXT NOT NULL DEFAULT '',
    location_id INTEGER REFERENCES locations(id),
    summary TEXT NOT NULL,
    applied INTEGER NOT NULL DEFAULT 0,
    source_message_start INTEGER,
    source_message_end INTEGER,
    model TEXT,
    mutator_version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS kev_results (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    state_text TEXT NOT NULL DEFAULT '',
    response_json TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

MIGRATION_COLUMNS = {
    "characters": {
        "home_location_id": "INTEGER REFERENCES locations(id)",
        "is_user": "INTEGER NOT NULL DEFAULT 0",
        "avatar": "BLOB",
        "avatar_mime": "TEXT",
    },
    "messages": {"character_id": "INTEGER REFERENCES characters(id)"},
    "sessions": {
        "last_extracted_id": "INTEGER NOT NULL DEFAULT 0",
        "location_id": "INTEGER REFERENCES locations(id)",
    },
    "character_traits": {"kind": "TEXT NOT NULL DEFAULT 'state'"},
    "schedule_overrides": {
        "start_time": "TEXT",
        "end_time": "TEXT",
    },
    "events": {
        "importance": "INTEGER NOT NULL DEFAULT 1",
        "source_message_start": "INTEGER",
        "source_message_end": "INTEGER",
        "model": "TEXT",
        "prompt_version": "INTEGER NOT NULL DEFAULT 1",
    },
}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, columns in MIGRATION_COLUMNS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if not existing:
            continue
        for name, declaration in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
    _migrate_facts(conn)
    conn.commit()


FACTS_SCHEMA_VERSION = 2


def _migrate_facts(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= FACTS_SCHEMA_VERSION:
        return
    existing = conn.execute("SELECT COUNT(*) AS n FROM facts").fetchone()["n"]
    if existing == 0:
        traits = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='character_traits'"
        ).fetchone()
        if traits is not None:
            conn.execute(
                "INSERT INTO facts (id, character_id, text, kind, start_time, end_time) "
                "SELECT id, character_id, trait, COALESCE(kind, 'state'), start_time, end_time "
                "FROM character_traits"
            )
        events = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='events'"
        ).fetchone()
        if events is not None:
            offset = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM facts").fetchone()["m"]
            conn.execute(
                f"INSERT INTO facts (id, character_id, character_ids, text, kind, start_time, end_time, "
                f"location_id, importance, superseded_by, source_message_start, source_message_end, model, prompt_version) "
                f"SELECT id + {int(offset)}, NULL, character_ids, summary, kind, timestamp_world, time_end, "
                f"location_id, COALESCE(importance, 1), "
                f"CASE WHEN superseded_by IS NULL THEN NULL ELSE superseded_by + {int(offset)} END, "
                f"source_message_start, source_message_end, model, COALESCE(prompt_version, 1) FROM events"
            )
    conn.execute(f"PRAGMA user_version = {FACTS_SCHEMA_VERSION}")


def connect(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def init_world_state(conn: sqlite3.Connection, start_time: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO world_state (id, world_time) VALUES (1, ?)",
        (start_time,),
    )
    conn.commit()
