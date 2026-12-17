import sqlite3

from app.db import connect, init_world_state
from app.facts import add_fact, close_fact, edit_fact, memory_facts, query


def test_migration_copies_traits_and_events_once(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
        CREATE TABLE character_traits (id INTEGER PRIMARY KEY, character_id INTEGER, trait TEXT, start_time TEXT, end_time TEXT);
        CREATE TABLE events (id INTEGER PRIMARY KEY, timestamp_world TEXT NOT NULL, time_end TEXT, kind TEXT NOT NULL,
            character_ids TEXT DEFAULT '', location_id INTEGER, summary TEXT NOT NULL, superseded_by INTEGER);
        INSERT INTO characters (name) VALUES ('Mira');
        INSERT INTO character_traits (id, character_id, trait, start_time) VALUES (5, 1, 'fatiguée', '2087-03-15T08:00');
        INSERT INTO events (id, timestamp_world, kind, character_ids, summary) VALUES (3, '2087-03-15T09:00', 'fact', '1', 'Mira a couru');
        INSERT INTO events (id, timestamp_world, kind, character_ids, summary, superseded_by) VALUES (4, '2087-03-15T10:00', 'fact', '1', 'ancienne version', 3);
        """
    )
    old.commit()
    old.close()

    conn = connect(path)
    trait = conn.execute("SELECT * FROM facts WHERE id = 5").fetchone()
    assert trait["text"] == "fatiguée"
    assert trait["kind"] == "state"
    assert trait["character_id"] == 1
    event = conn.execute("SELECT * FROM facts WHERE text = 'Mira a couru'").fetchone()
    assert event["start_time"] == "2087-03-15T09:00"
    assert event["character_ids"] == "1"
    assert event["kind"] == "fact"
    replaced = conn.execute("SELECT * FROM facts WHERE text = 'ancienne version'").fetchone()
    assert replaced["superseded_by"] == 3 + 5

    conn.execute(
        "INSERT INTO character_traits (character_id, trait, start_time) VALUES (1, 'nouveau', '2087-03-15T11:00')"
    )
    conn.commit()
    conn.close()
    conn2 = connect(path)
    assert conn2.execute("SELECT COUNT(*) AS n FROM facts").fetchone()["n"] == 3


def test_add_close_edit_query(tmp_path):
    conn = connect(tmp_path / "world.db")
    init_world_state(conn, "2087-03-15T08:00")
    cid = conn.execute("INSERT INTO characters (name) VALUES ('Mira')").lastrowid
    conn.commit()
    fid = add_fact(conn, "fatiguée", "2087-03-15T08:00", kind="state", character_id=cid)
    add_fact(conn, "Mira a couru", "2087-03-15T09:00", character_ids=str(cid))
    conn.commit()

    assert len(query(conn, character_id=cid, open_only=True)) == 1
    assert close_fact(conn, fid, "2087-03-15T10:00") is True
    assert close_fact(conn, fid, "2087-03-15T11:00") is False
    assert query(conn, character_id=cid, open_only=True) == []
    assert edit_fact(conn, fid, "épuisée", "state") is False
    closed = query(conn, character_id=cid, closed_only=True)
    assert [r["text"] for r in closed] == ["fatiguée"]
    assert [r["text"] for r in query(conn, kinds=("fact",))] == ["Mira a couru"]


def test_memory_facts_policy(tmp_path):
    conn = connect(tmp_path / "world.db")
    init_world_state(conn, "2087-03-15T08:00")
    cid = conn.execute("INSERT INTO characters (name) VALUES ('Mira')").lastrowid
    conn.commit()
    add_fact(conn, "fatiguée", "2087-03-15T08:00", kind="state", character_id=cid)
    add_fact(conn, "Mira a couru", "2087-03-15T08:30", character_ids=str(cid))
    injured = add_fact(conn, "blessée", "2087-03-15T07:00", kind="state", character_id=cid)
    close_fact(conn, injured, "2087-03-15T09:00")
    add_fact(conn, "mutation appliquée", "2087-03-15T08:00", kind="mutation")
    add_fact(conn, "fait d'un autre", "2087-03-15T08:00", character_ids="42")
    conn.commit()

    texts = [r["text"] for r in memory_facts(conn, cid)]
    assert "Mira a couru" in texts
    assert "blessée" in texts
    assert "fatiguée" not in texts
    assert "mutation appliquée" not in texts
    assert "fait d'un autre" not in texts
